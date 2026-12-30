"""The Pravi look for every email, with the logo, colours and fonts of the intranet.

Tables and inline styles, because mail programs ignore most other CSS. Gmail and Outlook do not load fonts, so there the
closest font on the computer is used.
"""
import re
from pathlib import Path

from django.core.mail import EmailMultiAlternatives
from django.utils.html import conditional_escape, format_html, format_html_join, linebreaks, urlize
from django.utils.safestring import mark_safe

from apps.common.services.formatting import to_html

LOGO = (Path(__file__).resolve().parents[1] / "assets" / "pravi-logo.png").read_bytes()
LOGO_ID = "logo@pravi"

# As in src/app/styles/tokens.css of the frontend.
PAPER, INK, SOFT, RULE = "#faf6ec", "#0b1430", "#4a567a", "#e8e1cc"
ORANGE, ORANGE_DEEP, DANGER = "#ea7521", "#c2570f", "#c23b33"
SANS = "font-family:'DM Sans','Segoe UI',Arial,Helvetica,sans-serif"
SERIF = "font-family:'DM Serif Display',Georgia,'Times New Roman',serif"
# Background, border and text of a button.
MAIN = (ORANGE_DEEP, ORANGE_DEEP, "#ffffff")
BUTTONS = {"Reject": ("#ffffff", DANGER, DANGER)}

HEAD = mark_safe(
    '<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
    '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;600&amp;family=DM+Serif+Display&amp;display=swap">'
    # Outlook would show Times New Roman for a font it does not know.
    '<!--[if mso]><style>h1{font-family:Georgia,serif!important}p,td,a{font-family:Arial,sans-serif!important}</style><![endif]-->')


class PraviEmail(EmailMultiAlternatives):
    """Plain text with a page for mail programs that show one. The logo travels inside the page, so nothing has to be loaded."""

    def message(self, **options):
        message = super().message(**options)
        page = message.get_body(("html",))
        if page is not None and f"cid:{LOGO_ID}" in page.get_content():
            page.add_related(LOGO, "image", "png", cid=f"<{LOGO_ID}>", disposition="inline", filename="pravi-logo.png")
        return message


def _button(address, label):
    background, border, color = BUTTONS.get(label, MAIN)
    return format_html(
        '<td style="padding:0 10px 0 0"><table role="presentation" cellpadding="0" cellspacing="0"><tr>'
        '<td bgcolor="{0}" style="border-radius:10px;mso-padding-alt:12px 26px">'
        '<a href="{3}" style="display:inline-block;padding:11px 25px;border:1px solid {1};border-radius:10px;background:{0};'
        'color:{2};{4};font-size:15px;line-height:20px;font-weight:600;text-decoration:none">{5}</a></td></tr></table></td>',
        background, border, color, address, mark_safe(SANS), label)


def button(address, label):
    """One button on a line of its own."""
    return format_html('<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 16px"><tr>{}</tr></table>', _button(address, label))


def _styled(html):
    """Mail programs need the style on each tag. to_html and linebreaks only give tags without attributes."""
    text = f"color:{INK};{SANS};font-size:15px;line-height:23px"
    for tag, style in (("p", f"margin:0 0 16px;{text}"), ("h3", f"margin:0 0 8px;{text};font-weight:600"),
                       ("li", f"margin:0 0 4px;{text}")):
        html = html.replace(f"<{tag}>", f'<{tag} style="{style}">')
    depth = 0

    def list_tag(match):
        nonlocal depth
        depth += -1 if match[1] else 1
        # A list inside a point leaves no gap before the next point.
        return match[0] if match[1] else f'<{match[2]} style="margin:0 0 {16 if depth == 1 else 0}px;padding:0 0 0 24px">'
    html = re.sub(r"<(/?)(ul|ol)>", list_tag, html)
    return html.replace("<a ", '<a style="color:#1a4fbd" ')


def paragraphs(text):
    return mark_safe(_styled(linebreaks(urlize(text, autoescape=True))))


def render(*, body, title="", details=(), buttons=(), after="", note="", footer="Pravi Research", formatted=False):
    """details are (name, value) and buttons (label, full address). Everything is escaped, except the formatting of a formatted body
    and HTML marked safe in after."""
    sans, serif = mark_safe(SANS), mark_safe(SERIF)
    parts = []
    if title:
        parts.append(format_html(
            '<h1 style="margin:0;color:{};{};font-size:25px;line-height:32px;font-weight:400">{}</h1>'
            '<div style="width:28px;height:3px;margin:10px 0 18px;border-radius:3px;background:{};font-size:0;line-height:0">&nbsp;</div>',
            INK, serif, title, ORANGE))
    parts.append(mark_safe(_styled(urlize(to_html(body)))) if formatted else paragraphs(body))
    if details:
        rows = format_html_join("", (
            '<tr><td style="padding:9px 24px 9px 0;border-top:1px solid ' + RULE + ';color:' + SOFT + ';' + SANS + ';font-size:14px">{}</td>'
            '<td style="padding:9px 0;border-top:1px solid ' + RULE + ';color:' + INK + ';' + SANS + ';font-size:14px;font-weight:600">{}</td></tr>'),
            details)
        parts.append(format_html(
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 24px;border-bottom:1px solid {}">{}</table>',
            RULE, rows))
    if buttons:
        cells = mark_safe("".join(_button(address, label) for label, address in buttons))
        parts.append(format_html('<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 4px"><tr>{}</tr></table>', cells))
    if after:
        parts.append(conditional_escape(after))
    if note:
        parts.append(format_html('<p style="margin:16px 0 0;color:{};{};font-size:13px;line-height:19px">{}</p>', SOFT, sans, note))
    return format_html(
        '<!DOCTYPE html><html lang="en"><head>{head}</head><body style="margin:0;padding:0;background:{paper}">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{paper}" style="background:{paper}"><tr>'
        '<td align="center" style="padding:32px 12px">'
        '<table role="presentation" width="580" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:580px;background:#ffffff;border:1px solid {rule};border-radius:14px;border-collapse:separate;overflow:hidden">'
        '<tr><td bgcolor="#fdeedd" style="padding:20px 30px;background:#fdeedd;background-image:linear-gradient(100deg,#fff8ee,#fbdfc4);'
        'border-bottom:1px solid {rule};border-radius:13px 13px 0 0">'
        '<img src="cid:{logo}" width="121" height="40" alt="Pravi" '
        'style="display:block;border:0;color:#1a4fbd;{sans};font-size:26px;font-weight:600"></td></tr>'
        '<tr><td style="padding:28px 30px 30px">{content}</td></tr></table>'
        '<p style="margin:18px 0 0;color:{soft};{sans};font-size:12px;line-height:18px">{footer}</p>'
        '</td></tr></table></body></html>',
        head=HEAD, paper=PAPER, rule=RULE, logo=LOGO_ID, sans=sans, soft=SOFT, footer=footer, content=mark_safe("".join(parts)))
