"""Mobile numbers are Indian: ten digits that start with 6 to 9, kept as +91 98765 43210."""
import re

WRONG = 'Enter a 10 digit Indian mobile number, such as +91 98765 43210'


def indian_mobile(text):
    """The number in the one form in which it is kept, or None."""
    match = re.fullmatch(r'(?:\+91|0091|91|0)?([6-9][0-9]{9})', re.sub(r'[\s()-]', '', text or ''))
    return f'+91 {match[1][:5]} {match[1][5:]}' if match else None
