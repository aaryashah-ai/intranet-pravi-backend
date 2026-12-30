"""One layout for emails with buttons. Tables and inline styles, because mail programs ignore most other CSS."""
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from apps.common.services.formatting import to_html

FONT = "font-family:Arial,Helvetica,sans-serif"
MAIN = "background:#1a4fbd;color:#ffffff;border:1px solid #1a4fbd"
STYLES = {"Reject": "background:#ffffff;color:#b3261e;border:1px solid #b3261e"}


def letter(body):
    """An email to a candidate: the text as it was written, without a frame. to_html escapes everything but the formatting."""
    return format_html(
        '<!DOCTYPE html><html lang="en"><body style="margin:0;padding:20px;background:#ffffff">'
        '<div style="max-width:640px;color:#0b1430;' + FONT + ';font-size:15px;line-height:23px">{}</div></body></html>',
        mark_safe(to_html(body)))


def render(*, title, body, details=(), buttons=(), note=""):
    """details are (name, value) and buttons (label, full address). Everything is escaped."""
    rows = format_html_join("", (
        '<tr><td style="padding:5px 20px 5px 0;color:#4a567a;' + FONT + ';font-size:14px">{}</td>'
        '<td style="padding:5px 0;color:#0b1430;' + FONT + ';font-size:14px;font-weight:bold">{}</td></tr>'), details)
    cells = format_html_join("", (
        '<td style="padding:0 10px 0 0"><a href="{}" style="display:inline-block;padding:11px 24px;border-radius:8px;'
        + FONT + ';font-size:15px;font-weight:bold;text-decoration:none;{}">{}</a></td>'),
        ((address, STYLES.get(label, MAIN), label) for label, address in buttons))
    return format_html(
        '<!DOCTYPE html><html lang="en"><body style="margin:0;background:#faf6ec">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf6ec"><tr>'
        '<td align="center" style="padding:28px 12px">'
        '<table role="presentation" width="560" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:560px;background:#ffffff;border:1px solid #e6dfcb;border-radius:12px">'
        '<tr><td style="padding:26px 28px">'
        '<p style="margin:0 0 14px;color:#c2570f;' + FONT + ';font-size:13px;font-weight:bold">Pravi Intranet</p>'
        '<h1 style="margin:0 0 10px;color:#0b1430;' + FONT + ';font-size:20px;line-height:27px">{}</h1>'
        '<p style="margin:0 0 16px;color:#0b1430;' + FONT + ';font-size:15px;line-height:22px">{}</p>'
        '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 20px">{}</table>'
        '<table role="presentation" cellpadding="0" cellspacing="0"><tr>{}</tr></table>'
        '<p style="margin:18px 0 0;color:#4a567a;' + FONT + ';font-size:13px;line-height:19px">{}</p>'
        '</td></tr></table></td></tr></table></body></html>', title, body, rows, cells, note)
