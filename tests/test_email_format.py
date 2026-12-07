import pytest

import client


def test_build_email_message_plain():
    msg = client.build_email_message("a@yahoo.com", "b@yahoo.com", "Hi", "Hello **world**")
    assert msg.get_content_type() == "text/plain"
    assert "Hello **world**" in msg.get_content()


def test_build_email_message_markdown():
    msg = client.build_email_message(
        "a@yahoo.com", "b@yahoo.com", "Hi", "Hello **world**", body_format="markdown"
    )
    assert msg.get_content_type() == "multipart/alternative"
    plain_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    assert "Hello **world**" in plain_part.get_content()
    assert "<strong>world</strong>" in html_part.get_content()


def test_build_email_message_html():
    msg = client.build_email_message(
        "a@yahoo.com", "b@yahoo.com", "Hi", "<p>Hello <b>world</b></p>", body_format="html"
    )
    assert msg.get_content_type() == "multipart/alternative"
    plain_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    assert "Hello world" in plain_part.get_content()
    assert "<p>Hello <b>world</b></p>" in html_part.get_content()


def test_build_email_message_invalid_format():
    with pytest.raises(ValueError, match="Unsupported body_format"):
        client.build_email_message("a@yahoo.com", "b@yahoo.com", "Hi", "test", body_format="rtf")
