"""Text with bold, italic, underline, headings and lists, as HTML or as plain text.

People write it in the editor of the frontend, which saves markdown (src/shared/lib/formatting.ts reads it the same way).
Older plain text is valid too. Everything outside these formats is escaped, so the HTML is safe to show.
"""
import re

from markdown_it import MarkdownIt

# Markdown has no underline. The editor also uses tags for a new line inside a bullet and for styles that overlap.
TAG = re.compile(r'<(u|em|strong|br)\s*/?>', re.IGNORECASE)
SIGNS = re.compile(r'[\\`*_\[\]<>&~#]')


def _tag(state, silent):
    match = TAG.match(state.src, state.pos)
    if match is None:
        return False
    name = match[1].lower()
    if name == 'br':
        if not silent:
            state.push('hardbreak', 'br', 0)
        state.pos = match.end()
        return True
    end = re.compile(f'</{name}>', re.IGNORECASE).search(state.src, match.end(), state.posMax)
    if end is None:
        return False
    if not silent:
        last = state.posMax
        state.push(f'{name}_open', name, 1)
        state.pos, state.posMax = match.end(), end.start()
        state.md.inline.tokenize(state)
        state.posMax = last
        state.push(f'{name}_close', name, -1)
    state.pos = end.end()
    return True


# Links and pictures are left out: text on the website or in an email should not lead or load from elsewhere.
MARKDOWN = MarkdownIt('commonmark', {'html': False, 'breaks': True}).disable(
    ['code', 'fence', 'backticks', 'blockquote', 'hr', 'reference', 'lheading', 'link', 'image', 'autolink'])
MARKDOWN.inline.ruler.before('emphasis', 'tag', _tag)


def _tokens(text):
    # Markdown joins empty lines. The editor shows them, so they stay.
    text = re.sub(r'\n{4,}', lambda lines: '\n\n' + '&nbsp;\n\n' * (len(lines[0]) // 2 - 1), text.replace('\r\n', '\n'))
    tokens = MARKDOWN.parse(text)
    for token in tokens:
        if token.type in ('heading_open', 'heading_close'):
            token.tag = 'h3'
    return tokens


def as_plain(value):
    """A name or title inside formatted text, so that a sign in it is not read as formatting."""
    return SIGNS.sub(lambda sign: '\\' + sign[0], value)


def to_html(text):
    # Without the new line after a break, which pages that keep new lines would show as a second one.
    return MARKDOWN.renderer.render(_tokens(text), MARKDOWN.options, {}).strip().replace('<br />\n', '<br />')


def to_text(text):
    """For places that show no formatting: no signs, and bullets stay bullets."""
    blocks, lists, marker = [], [], None
    for token in _tokens(text):
        if token.type in ('bullet_list_open', 'ordered_list_open'):
            lists.append(token.attrs.get('start', 1) if token.type.startswith('ordered') else None)
        elif token.type in ('bullet_list_close', 'ordered_list_close'):
            lists.pop()
        elif token.type == 'list_item_open':
            marker = '• ' if lists[-1] is None else f'{lists[-1]}. '
            if lists[-1] is not None:
                lists[-1] += 1
        elif token.type == 'inline':
            words = ''.join('\n' if part.type in ('softbreak', 'hardbreak') else part.content for part in token.children)
            words = '' if words == '\xa0' else words
            indent = '    ' * (len(lists) - 1) if lists else ''
            first = indent + (marker or ('  ' if lists else ''))
            rest = ' ' * len(first)
            # The points of a list stay together. Everything else has an empty line before it.
            gap = '' if not blocks else '\n' if lists and blocks[-1][0] else '\n\n'
            blocks.append((bool(lists), gap + first + words.replace('\n', '\n' + rest)))
            marker = None
    return ''.join(block for _, block in blocks)
