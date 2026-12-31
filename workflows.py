"""Generalized state-machine workflow engine for Yahoo Email (powered by `transitions`)."""

import time
from typing import Callable, Optional

from transitions import Machine

import client
import database

VALID_STEP_TYPES = {"select", "move", "delete", "sync", "archive", "folder"}
VALID_WHEN_KEYS = {"selected_gt", "selected_eq", "moved_gt", "moved_eq", "deleted_gt", "deleted_eq"}
TRASH_NAMES = {"trash", "deleted", "deleted items", "bin"}
MAX_BULK_UIDS = 9000


def _resolve_select(step: dict) -> tuple[str, list[int], int]:
    """Resolve a `select` step against local SQLite. Returns (folder, uids, total_bytes)."""
    folder = step.get("folder") or "INBOX"
    if folder.upper() == "INBOX":
        folder = "INBOX"

    if "uids" in step and step["uids"] is not None:
        uids = [int(u) for u in step["uids"]]
        if not uids:
            return folder, [], 0
        total_bytes = 0
        with database.get_connection() as conn:
            for i in range(0, len(uids), 998):
                chunk = uids[i:i + 998]
                ph = ",".join("?" for _ in chunk)
                row = conn.execute(
                    f"SELECT SUM(size) FROM emails WHERE folder = ? AND uid IN ({ph})",
                    [folder] + chunk,
                ).fetchone()
                total_bytes += row[0] or 0
        return folder, uids, total_bytes

    if step.get("where"):
        matches = database.query_emails_where(folder, step["where"])
        uids = [int(m["uid"]) for m in matches]
        total_bytes = sum(int(m.get("size") or 0) for m in matches)
        return folder, uids, total_bytes

    rows = database.search_emails(
        search_query=step.get("query") or "",
        folder_name=folder,
        limit=MAX_BULK_UIDS + 1,
        offset=0,
        since=step.get("since"),
        before=step.get("before"),
        from_domain=step.get("from_domain"),
        has_attachments=bool(step.get("has_attachments", False)),
        return_total=False,
        subject_filter=step.get("subject"),
        sender_filter=step.get("sender"),
    )
    if step.get("unread_only"):
        rows = [r for r in rows if not r.get("seen")]
    if step.get("subject"):
        subj_needle = str(step["subject"]).lower()
        rows = [r for r in rows if subj_needle in (r.get("subject") or "").lower()]
    if step.get("sender"):
        sender_needle = str(step["sender"]).lower()
        rows = [r for r in rows if sender_needle in (r.get("sender") or "").lower()]
    uids = [int(r["uid"]) for r in rows]
    total_bytes = sum(int(r.get("size") or 0) for r in rows)
    return folder, uids, total_bytes


def _check_when(when: Optional[dict], *, selected: int, moved: int = 0, deleted: int = 0) -> bool:
    """Evaluate a declarative `when` condition against workflow counts."""
    if not when:
        return True
    metrics = {
        "selected": selected,
        "moved": moved,
        "deleted": deleted,
    }
    for key, target in when.items():
        field, op = key.rsplit("_", 1)
        val = metrics[field]
        if op == "gt" and not (val > target):
            return False
        if op == "eq" and not (val == target):
            return False
    return True


def validate_steps(steps: list[dict]) -> list[str]:
    """Return a list of validation error strings (empty if valid)."""
    errors = []
    if not isinstance(steps, list) or not steps:
        return ["Workflow must contain a non-empty list of steps."]

    last_move_target = None
    for idx, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            errors.append(f"Step {idx}: must be an object.")
            continue
        stype = (step.get("type") or "").strip().lower()
        if stype not in VALID_STEP_TYPES:
            errors.append(f"Step {idx}: unknown type '{stype}' (valid: {sorted(VALID_STEP_TYPES)}).")
            continue
        when = step.get("when")
        if when is not None:
            if not isinstance(when, dict) or not when:
                errors.append(f"Step {idx} ({stype}): 'when' must be a non-empty object.")
            else:
                for wk, wv in when.items():
                    if wk not in VALID_WHEN_KEYS:
                        errors.append(f"Step {idx} ({stype}): unknown 'when' key '{wk}' (valid: {sorted(VALID_WHEN_KEYS)}).")
                    elif isinstance(wv, bool) or not isinstance(wv, int):
                        errors.append(f"Step {idx} ({stype}): 'when.{wk}' must be an integer.")
        if stype == "move":
            if not step.get("target_folder"):
                errors.append(f"Step {idx} (move): missing 'target_folder'.")
            else:
                last_move_target = step["target_folder"]
        elif stype == "sync":
            if not step.get("folders"):
                errors.append(f"Step {idx} (sync): missing 'folders' list.")
        elif stype == "archive":
            aname = step.get("name")
            if not aname:
                errors.append(f"Step {idx} (archive): missing 'name'.")
            else:
                d = database.get_export_def(aname)
                if not d:
                    errors.append(f"Step {idx} (archive): archive definition '{aname}' not found.")
                elif last_move_target and d.get("folder") and d["folder"].lower() != last_move_target.lower():
                    errors.append(
                        f"Step {idx} (archive): archive '{aname}' targets folder '{d['folder']}', "
                        f"which does not match prior move target '{last_move_target}'."
                    )
        elif stype == "folder":
            act = (step.get("action") or "create").strip().lower()
            if act not in {"create", "rename", "delete"}:
                errors.append(f"Step {idx} (folder): unknown action '{act}' (valid: create, rename, delete).")
            if not step.get("name"):
                errors.append(f"Step {idx} (folder): missing 'name'.")
            if act == "rename" and not step.get("new_name"):
                errors.append(f"Step {idx} (folder): missing 'new_name' for rename.")
    return errors


class WorkflowRunner:
    """State-machine runner for a sequence of Yahoo Email workflow steps."""

    states = ["IDLE", "VALIDATING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"]

    def __init__(
        self,
        steps: list[dict],
        workflow_name: Optional[str] = None,
        job_id: Optional[str] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        allow_permanent_delete: bool = False,
    ):
        self.steps = steps
        self.workflow_name = workflow_name
        self.job_id = job_id
        self.cancel_check = cancel_check
        self.allow_permanent_delete = allow_permanent_delete
        self.ctx: dict = {
            "source_folder": None,
            "target_folder": None,
            "uids": [],
            "moved": 0,
            "deleted": 0,
        }
        self.log_lines: list[str] = []
        self.error_msg: Optional[str] = None

        self.machine = Machine(model=self, states=WorkflowRunner.states, initial="IDLE")
        self.machine.add_transition("begin_validation", "IDLE", "VALIDATING", after="_sync_job_state")
        self.machine.add_transition("begin_run", "VALIDATING", "RUNNING", after="_sync_job_state")
        self.machine.add_transition("finish", "RUNNING", "COMPLETED", after="_sync_job_state")
        self.machine.add_transition("fail", "*", "FAILED", after="_sync_job_state")
        self.machine.add_transition("cancel", "*", "CANCELLED", after="_sync_job_state")

    def _sync_job_state(self) -> None:
        if not self.job_id:
            return
        status_map = {
            "VALIDATING": "running",
            "RUNNING": "running",
            "COMPLETED": "completed",
            "FAILED": "failed",
            "CANCELLED": "user_cancelled",
        }
        db_status = status_map.get(self.state, "running")
        fields = {"status": db_status, "lines": "\n".join(self.log_lines)}
        if self.error_msg:
            fields["error"] = self.error_msg
        if self.state in ("COMPLETED", "FAILED", "CANCELLED"):
            fields["current_item"] = None
            fields["finished_at"] = time.time()
        database.update_job(self.job_id, **fields)

    def preview(self) -> str:
        """Dry-run validation and selection preview without mutating Yahoo or SQLite."""
        errs = validate_steps(self.steps)
        if errs:
            return "Validation failed:\n" + "\n".join(f"  - {e}" for e in errs)

        lines = [f"Workflow dry-run ({len(self.steps)} step(s)):"]
        selections: list[tuple[Optional[str], int]] = [(None, 0)]
        for idx, step in enumerate(self.steps, 1):
            stype = step["type"].lower()
            when = step.get("when") or {}
            selected_conditions = {key: value for key, value in when.items() if key.startswith("selected_")}
            needs_run_counts = len(selected_conditions) != len(when)
            matching = [
                (folder, count) for folder, count in selections
                if _check_when(selected_conditions, selected=count)
            ]
            if not matching:
                lines.append(f"  {idx}. {stype}: [skipped, when={when}]")
                continue
            is_conditional = needs_run_counts or len(matching) != len(selections)
            when_note = f" [conditional, when={when}]" if is_conditional else ""
            if stype == "select":
                folder, uids, total_bytes = _resolve_select(step)
                selection = (folder, len(uids))
                # Keep prior selections for branches where this step may be skipped.
                if not needs_run_counts:
                    selections = [previous for previous in selections if previous not in matching]
                if selection not in selections:
                    selections.append(selection)
                mb = total_bytes / (1024 * 1024)
                lines.append(f"  {idx}. select ({folder}): {len(uids):,} email(s) matched ({mb:.2f} MB){when_note}")
                if len(uids) > MAX_BULK_UIDS:
                    lines.append(f"     ERROR: exceeds {MAX_BULK_UIDS} UID safety limit.")
            elif stype in ("move", "delete"):
                sources = " or ".join(
                    f"{count:,} email(s) from '{folder}'" if folder else "0 email(s) selected"
                    for folder, count in matching
                )
                target = f"'{step['target_folder']}'" if stype == "move" else "Trash"
                lines.append(f"  {idx}. {stype}: {sources} -> {target}{when_note}")
            elif stype == "sync":
                lines.append(f"  {idx}. sync: folders={step['folders']}, days={step.get('days')}{when_note}")
            elif stype == "archive":
                lines.append(f"  {idx}. archive: definition '{step['name']}'{when_note}")
            elif stype == "folder":
                act = (step.get("action") or "create").strip().lower()
                extra = f" -> '{step['new_name']}'" if act == "rename" else ""
                lines.append(f"  {idx}. folder ({act}): '{step.get('name')}'{extra}{when_note}")
        lines.append("Re-run with dry_run=False to execute.")
        return "\n".join(lines)

    def execute(self) -> str:
        """Execute all workflow steps in sequence."""
        self.begin_validation()
        errs = validate_steps(self.steps)
        if errs:
            self.error_msg = "; ".join(errs)
            self.log_lines.append(f"validation | failed | {self.error_msg}")
            self.fail()
            if self.workflow_name:
                database.record_workflow_run(self.workflow_name, "failed")
            return self.error_msg

        self.begin_run()
        total_steps = len(self.steps)
        try:
            with client.IMAPConnectionManager() as mail:
                for idx, step in enumerate(self.steps, 1):
                    if self.cancel_check and self.cancel_check():
                        self.error_msg = f"Cancelled by user before step {idx}/{total_steps} ({step['type']})"
                        self.log_lines.append(f"step {idx}/{total_steps} | cancelled")
                        self.cancel()
                        if self.workflow_name:
                            database.record_workflow_run(self.workflow_name, "user_cancelled")
                        return self.error_msg

                    stype = step["type"].lower()
                    if self.job_id:
                        database.update_job(
                            self.job_id,
                            current_item=f"step {idx}/{total_steps}: {stype}",
                            processed=idx - 1,
                        )

                    if not _check_when(
                        step.get("when"),
                        selected=len(self.ctx["uids"]),
                        moved=self.ctx["moved"],
                        deleted=self.ctx["deleted"],
                    ):
                        self.log_lines.append(f"step {idx} {stype} | skipped | when={step['when']}")
                        if self.job_id:
                            database.update_job(
                                self.job_id,
                                processed=idx,
                                succeeded=idx,
                                lines="\n".join(self.log_lines),
                            )
                        continue

                    if stype == "select":
                        folder, uids, total_bytes = _resolve_select(step)
                        if len(uids) > MAX_BULK_UIDS:
                            raise RuntimeError(f"Selection matched {len(uids)} emails (max {MAX_BULK_UIDS}).")
                        self.ctx["source_folder"] = folder
                        self.ctx["uids"] = uids
                        self.log_lines.append(f"step {idx} select | ok | folder={folder} matched={len(uids)}")

                    elif stype == "move":
                        uids = self.ctx["uids"]
                        src = self.ctx["source_folder"] or step.get("source_folder") or "INBOX"
                        dst = step["target_folder"]
                        self.ctx["target_folder"] = dst
                        if not uids:
                            self.log_lines.append(f"step {idx} move | skipped | 0 UIDs to move")
                        else:
                            ok = client.move_emails_batch(mail, src, uids, dst)
                            if not ok:
                                raise RuntimeError(client.get_last_error() or f"move {src} -> {dst} failed")
                            self.ctx["moved"] += len(uids)
                            self.log_lines.append(f"step {idx} move | ok | moved={len(uids)} {src} -> {dst}")

                    elif stype == "delete":
                        uids = self.ctx["uids"]
                        src = self.ctx["source_folder"] or "INBOX"
                        if not uids:
                            self.log_lines.append(f"step {idx} delete | skipped | 0 UIDs to delete")
                        elif src.lower() in TRASH_NAMES and not self.allow_permanent_delete:
                            self.log_lines.append(f"step {idx} delete | skipped | already in '{src}'")
                        else:
                            trash_folder = None
                            for f in client.list_folders(mail):
                                if f.lower() in TRASH_NAMES:
                                    trash_folder = f
                                    break
                            if trash_folder and src != trash_folder:
                                ok = client.move_emails_batch(mail, src, uids, trash_folder)
                                if not ok:
                                    raise RuntimeError(client.get_last_error() or "delete (move to Trash) failed")
                            else:
                                for u in uids:
                                    if not client.delete_email(mail, src, u):
                                        raise RuntimeError(client.get_last_error() or f"delete UID {u} failed")
                            self.ctx["deleted"] += len(uids)
                            self.log_lines.append(f"step {idx} delete | ok | deleted={len(uids)} from {src}")

                    elif stype == "sync":
                        folders = step["folders"]
                        days = step.get("days")
                        for f in folders:
                            before_cnt = len(database.get_local_uids(f))
                            client.sync_folder(mail, f, days=days)
                            after_cnt = len(database.get_local_uids(f))
                            # Fallback to full sync on target_folder if a move happened and incremental found 0 new
                            if (
                                days is not None
                                and self.ctx["moved"] > 0
                                and self.ctx["target_folder"]
                                and f.lower() == self.ctx["target_folder"].lower()
                                and after_cnt <= before_cnt
                            ):
                                client.sync_folder(mail, f, days=None)
                        self.log_lines.append(f"step {idx} sync | ok | folders={folders} days={days}")

                    elif stype == "archive":
                        aname = step["name"]
                        d = database.get_export_def(aname)
                        if not d:
                            raise RuntimeError(f"Archive definition '{aname}' not found.")
                        known_ids, cache_hit = database.load_validated_msgid_cache(d)
                        res = database.resolve_archive_targets(
                            folder=d["folder"],
                            where_clause=d["where_clause"],
                            sql_query=d["sql_query"],
                            known_msg_ids=known_ids if cache_hit else None,
                        )
                        exp, skp, updated_ids = client.export_to_mbox(
                            mail,
                            res["uids_by_folder"],
                            d["output_path"],
                            batch_size=d["batch_size"],
                            delete_after=False,
                            known_msg_ids=known_ids if cache_hit else None,
                            archive_label=aname,
                            verify_folder=res["folder"],
                            return_ids=True,
                            cancel_check=self.cancel_check,
                        )
                        database.record_export_def_run(aname, exp, d["output_path"], msgid_set=updated_ids)
                        self.log_lines.append(
                            f"step {idx} archive | ok | name={aname} exported={exp} skipped={res['pre_skipped'] + skp} total_in_mbox={len(updated_ids)}"
                        )

                    elif stype == "folder":
                        act = (step.get("action") or "create").strip().lower()
                        fname = step["name"]
                        if act == "create":
                            ok, msg = client.create_folder(mail, fname)
                        elif act == "rename":
                            ok, msg = client.rename_folder(mail, fname, step["new_name"])
                        elif act == "delete":
                            ok, msg = client.delete_folder(mail, fname)
                        else:
                            ok, msg = False, f"Unknown folder action '{act}'"
                        if not ok:
                            raise RuntimeError(msg)
                        self.log_lines.append(f"step {idx} folder ({act}) | ok | {msg}")

                    if self.job_id:
                        database.update_job(
                            self.job_id,
                            processed=idx,
                            succeeded=idx,
                            lines="\n".join(self.log_lines),
                        )

            self.finish()
            if self.workflow_name:
                database.record_workflow_run(self.workflow_name, "completed")
            return "\n".join(self.log_lines)
        except Exception as e:
            self.error_msg = str(e)
            self.log_lines.append(f"error | {e}")
            self.fail()
            if self.workflow_name:
                database.record_workflow_run(self.workflow_name, "failed")
            return f"Workflow failed: {e}"
