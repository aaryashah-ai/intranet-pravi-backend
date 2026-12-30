import pytest

from apps.common.services.formatting import as_plain, to_html, to_text


@pytest.mark.parametrize('text,html', [
    ('**b** *i* <u>u</u>', '<p><strong>b</strong> <em>i</em> <u>u</u></p>'),
    ('**a <u>b</u>** <u>c</u>', '<p><strong>a <u>b</u></strong> <u>c</u></p>'),
    ('<u>a *b*</u> <em>c</em>', '<p><u>a <em>b</em></u> <em>c</em></p>'),
    ('one<br>two\nthree', '<p>one<br />\ntwo<br />\nthree</p>'),
    ('### Title', '<h3>Title</h3>'), ('# Title', '<h3>Title</h3>'),
    ('a\n\n\n\nb', '<p>a</p>\n<p>\xa0</p>\n<p>b</p>'),
])
def test_formats(text, html):
    assert to_html(text) == html


def test_lists_inside_lists():
    text = '- one<br><br>same\n  - in\n    - deeper\n- two\n\n1. first\n2. second'
    assert to_html(text).count('<ul>') == 3 and '<ol>' in to_html(text)
    assert to_text(text) == ('• one\n  \n  same\n    • in\n        • deeper\n• two\n1. first\n2. second')


@pytest.mark.parametrize('text', [
    '<script>x</script>', '<img src=x onerror=x>', '<u onclick=x>y</u>', '[x](javascript:x)', '![x](https://a.test/x.png)',
    '<https://a.test>', '&lt;script&gt;', '<u><script></u>', '</u><u>', '<br onload=x>'])
def test_nothing_else_becomes_html(text):
    html = to_html(text)
    for tag in ('<script', '<img', '<a ', 'onclick=x>y</u', '<br onload'):
        assert tag not in html


def test_old_plain_text_stays_as_it_was():
    text = 'Dear Asha,\n\nThank you & see you at 5 < 6.\n\nRegards,\nHR Team\nPravi Research'
    assert to_text(text) == text
    assert to_html(text).endswith('<p>Regards,<br />\nHR Team<br />\nPravi Research</p>')


def test_signs_in_a_name_are_not_formatting():
    name = '*A_b_* <u>[C]</u> & #1 \\ ~x~ `y`'
    assert to_text(f'Dear **{as_plain(name)}**') == f'Dear {name}' and '<u>' not in to_html(as_plain(name))
