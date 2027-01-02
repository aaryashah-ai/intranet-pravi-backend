"""What the text of a resume seems to say about someone. Only guesses for HR to check: when unsure, leave it empty."""
import re
from pathlib import PurePosixPath

EMAIL = re.compile(r'(?<![\w.+-])[A-Za-z0-9][\w.+-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')
INDIAN_MOBILE = re.compile(r'(?<!\d)(?:(?:\+|00)?91[\s-]*|0)?([6-9](?:[\s-]?\d){9})(?!\d)')
OTHER_PHONE = re.compile(r'(?<![\d+])\+\d(?:[\s()-]?\d){7,13}(?!\d)')
# Words in the first lines of a resume, or in its file name, that are not part of a name.
NOT_A_NAME = set('''resume cv curriculum vitae biodata profile summary objective career professional personal details contact
address email mobile phone linkedin github portfolio education experience skills about me updated final new latest copy scan scanned
analyst associate consultant manager engineer developer designer intern executive officer researcher research senior junior
assistant director lead specialist coordinator marketing business data software university college institute school india
of the and for in at to with'''.split())

SECTIONS = {
    'education': r'(?:education(?:al)?|academic)(?: (?:background|details|qualifications?|profile|history))?|academics|qualifications?',
    'internships': r'(?:\w+ )?internships?(?: (?:experience|details))?',
    'experience': r'(?:(?:work|professional|employment|relevant) )?(?:experience|history)|employment|career history|'
                  r'work experience and internships?',
    'skills': r'(?:(?:technical|key|core|professional|it|computer) )?(?:skills|competencies)(?: (?:summary|set|and (?:tools|technologies|expertise)))?|'
              r'skill ?set|technical expertise|tools and technologies',
    'other': r'soft skills|(?:key |core )?strengths|(?:academic |personal |key )?projects?|'
             r'certifications?|certificates|courses|awards(?: and achievements)?|achievements|languages|interests|hobbies|'
             r'(?:career )?objective|(?:professional |career )?summary|profile|about me|declaration|references?|publications?|'
             r'personal (?:details|information)|extra ?curricular activities|volunteering|positions? of responsibility',
    'contact': r'contact(?: (?:me|details|information|info))?',
}
CITIES = '''Ahmedabad Gandhinagar Surat Vadodara Baroda Rajkot Bhavnagar Jamnagar Junagadh Anand Nadiad Mehsana Vapi Mumbai Pune
Nagpur Nashik Thane Aurangabad Kolhapur Solapur Bengaluru Bangalore Mysuru Mysore Mangaluru Hubli Chennai Coimbatore Madurai
Tiruchirappalli Hyderabad Secunderabad Warangal Vijayawada Visakhapatnam Guntur Tirupati Kochi Kozhikode Thiruvananthapuram
Delhi Gurugram Gurgaon Noida Ghaziabad Faridabad Chandigarh Mohali Ludhiana Amritsar Jalandhar Jaipur Jodhpur Udaipur Kota Ajmer
Lucknow Kanpur Varanasi Agra Prayagraj Allahabad Meerut Bareilly Dehradun Haridwar Shimla Jammu Srinagar Indore Bhopal Gwalior
Jabalpur Raipur Bhilai Ranchi Jamshedpur Dhanbad Patna Gaya Kolkata Howrah Durgapur Siliguri Bhubaneswar Cuttack Guwahati Goa
Panaji Puducherry'''.split() + ['Navi Mumbai', 'New Delhi', 'Greater Noida']
CITY = re.compile(r'\b(' + '|'.join(sorted(CITIES, key=len, reverse=True)) + r')\b', re.I)

MONTHS = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()
MONTH_NAME = (r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|'
              r'nov(?:ember)?|dec(?:ember)?)')
MONTH = r'(?:(?P<{0}_name>' + MONTH_NAME + r')\.?[\s,\'’]*|(?P<{0}_number>0?[1-9]|1[0-2])\s*[/.]\s*)?'
PERIOD = re.compile(r'(?i)(?<![\w/])' + MONTH.format('from') + r'(?P<from_year>(?:19|20)\d\d)\s*(?:-|–|—|\bto\b|\btill\b|\buntil\b)\s*(?:'
                    + MONTH.format('to') + r'(?P<to_year>(?:19|20)\d\d)|(?P<now>present|current|now|today|ongoing|(?:till )?date))(?!\w)')
YEARS = r'(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years?|yrs?)\b(?:\s*(?:and\s*)?(\d{1,2})\s*(?:months?|mos?)\b)?'
STATED_YEARS = re.compile(r'(?i)(?:\btotal\s+(?:work\s+)?experience\b[^\d\n]{0,12}|\bexperience\s*[:\-–]\s*)' + YEARS
                          + r'|(?<![\d.])' + YEARS + r"['’]?\s+(?:of\s+)?(?:[\w&,/-]+\s+){0,4}?experience\b")
# Only full-time work counts as experience. A "Management Trainee" is a normal job in India, so trainees do count.
NOT_FULL_TIME = re.compile(r'(?i)\b(?:intern|internships?|apprentice(?:ship)?|part[\s-]?time|freelanc(?:e|er|ing)|volunteer(?:ing)?|'
                           r'(?:summer|winter|industrial|vocational)\s+training)\b')
JOB_TITLE = re.compile(r'(?i)\b(?:engineer|developer|manager|analyst|consultant|executive|associate|assistant|officer|lead|architect|administrator|'
                       r'coordinator|accountant|teacher|professor|lecturer|designer|specialist|researcher|scientist|writer|editor|director|head|'
                       r'programmer|tester|technician|supervisor|operator|representative|recruiter|trainee|nurse|auditor)\b')
NOTICE = re.compile(r'(?i)\bnotice\s*(?:period)?\b[^\d\n]{0,20}?(?:(\d{1,3})\s*(days?|weeks?|months?)\b|(immediate|none|nil))')
AT_ONCE = re.compile(r'(?i)\bimmediate(?:ly)?\s+(?:joiner|available|joining)\b|\bavailable\s+immediately\b')
AVAILABLE_IN = re.compile(r'(?i)\b(?:available|can\s+join|joining)\s+(?:in|within|after)\s+(\d{1,3})\s*(days?|weeks?|months?)\b')

NOT_A_DATE = r'(?!\s+' + MONTH_NAME + r'\b)'
MARKS = {  # What starts a line about one part of someone's education. Twelve comes first: "senior secondary" is not "secondary".
    'class_12': r'(?i:\b(?:12\s*th' + NOT_A_DATE + r'|class\s*(?:12|xii)\b|std\.?\s*(?:12|xii)\b|xii(?:th)?\b|h\.?s\.?c\b|'
                r'(?:higher|senior)\s+secondary|intermediate\s*(?:\(|exam|education|college)))',
    'class_10': r'(?i:\b(?:10\s*th' + NOT_A_DATE + r'|class\s*(?:10|x)\b|std\.?\s*(?:10|x)\b|xth\b|s\.?s\.?c\b|s\.?s\.?l\.?c\b|'
                r'matriculation|secondary\s+(?:school|education|examination)|secondary\s*\(\s*(?:x|10)(?:th)?\s*\))|(?m:^[^\w\n]*X(?=\s*[,:(|])))',
    # Short names are read exactly as people write them, so that "about me" and "to be" are not a degree.
    'masters': r"(?:(?i:\bmaster(?:['’]?s)?\s+(?:of|in|degree)\b|\bpost\s?-?graduate\s+(?:diploma|degree)\b)|"
               r'\bM\.?\s?(?:Tech|TECH|Sc|SC|Com|COM|Phil|Pharm|Des|Arch|Ed)\b|\bM\.E\b|\bM\.A\b|\bMA\s+(?:in\b|\()|\bM\.?B\.?A\b|'
               r'\bM\.?C\.?A\b|\bPGDM\b|\bPGDBM\b|\bLL\.?M\b|\bMSW\b|\bMS\s+(?:in\b|\())',
    'degree': r"(?:(?i:\bbachelor(?:['’]?s)?\s+(?:of|in|degree)\b)|"
              r'\bB\.?\s?(?:Tech|TECH|Sc|SC|Com|COM|Pharm|Des|Arch|Ed|Voc)\b|\bB\.E\b|\bBE\s*(?:in\b|[(,–-])|\bB\.A\b|\bBA\s*(?:in\b|[(,–-])|'
              r'\bB\.?B\.?A\b|\bB\.?C\.?A\b|\bB\.?M\.?S\b|\bLL\.?B\b|\bM\.?B\.?B\.?S\b|\bBSW\b)',
}
MARK = re.compile('|'.join(f'(?P<{key}>{pattern})' for key, pattern in MARKS.items()))
SCORE = re.compile(r'(?i)(?<![\d.])(?:(?P<percent>(?:100|\d{2})(?:\.\d{1,2})?)\s*(?:%|per\s?cent\b)|'
                   r'(?:c?gpa|cpi)\s*(?:of\s*)?[:\-–]?\s*(?P<before>(?:10|\d)(?:\.\d{1,2})?)(?:\s*/\s*10)?(?![\d%])|'
                   r'(?P<after>(?:10|\d)(?:\.\d{1,2})?)\s*(?:/\s*10(?:\.0)?\b|c?gpa\b|cpi\b))')
HIGHER = re.compile(r'(?i)\b(?:university|institute|college|vidyapith|iit|nit|iim|iiit|bits)\b')
SPOKEN = set('english hindi gujarati marathi tamil telugu kannada malayalam bengali punjabi urdu odia sanskrit french german spanish'.split())
PLACE = re.compile(r'(?i)\b(?:university|institute|college|school|vidyapith|academy|iit|nit|iim|iiit|bits)\b')


def read_details(text, file_name, today, own_domains=()):
    text = text.replace('\u00a0', ' ').replace('\u200b', '')
    for joined, letters in (('ﬃ', 'ffi'), ('ﬄ', 'ffl'), ('ﬁ', 'fi'), ('ﬂ', 'fl'), ('ﬀ', 'ff')):  # Many PDFs draw these as one sign.
        text = text.replace(joined, letters)
    own = {domain.lower() for domain in own_domains}
    email = next((address.lower() for address in EMAIL.findall(text) if address.rsplit('@', 1)[1].lower() not in own), '')
    parts = sections(text)
    return {'full_name': name_from(text, file_name, email), 'email': email, 'phone': phone_from(text), 'city': city_from(text),
            'experience_years': experience_from(text, parts.get('experience', ''), today), 'notice_period_days': notice_from(text),
            **education_from(parts.get('education') or text, headline(text) if parts.get('education') else ''),
            'skills': skills_from(parts.get('skills', ''))}


def sections(text):
    """The text under each heading that is known."""
    parts, now = {}, None
    for line in text.splitlines():
        heading = heading_in(line)
        if heading:
            now = heading
        elif now:
            parts[now] = parts.get(now, '') + line + '\n'
    return parts or sections_beside(text)


def heading_in(line):
    if len(line) > 60:
        return None
    plain = re.sub(r'\s+', ' ', re.sub(r'[^a-z ]', ' ', line.lower().replace('&', ' and '))).strip()
    words = plain.split()
    if len(words) > 3 and len(plain.replace(' ', '')) < 2 * len(words):  # "S K I L L S": the letters stand apart, for looks.
        return next((key for key, pattern in SECTIONS.items() if re.fullmatch(pattern.replace(' ', ' ?'), ''.join(words))), None)
    return next((key for key, pattern in SECTIONS.items() if re.fullmatch(pattern, plain)), None)


def sections_beside(text):
    """For a resume with its headings in the margin, so that each is the first word of a line. One alone may be a job title."""
    parts, now = {}, None
    for line in text.splitlines():
        first, _, rest = line.strip().partition(' ')
        heading = first[:1].isupper() and rest[:1].strip() and not rest[:1].islower() and heading_in(first)
        now = heading or now
        if now:
            parts[now] = parts.get(now, '') + (rest if heading else line) + '\n'
    return parts if len(parts) > 1 else {}


def headline(text):
    """The lines above the first heading: the name, and often the degree."""
    top = []
    for line in [line for line in text.splitlines() if line.strip()][:10]:
        if sections(line + '\nx'):
            break
        top.append(line)
    return '\n'.join(top)


# ---------- name, phone and city ----------
def words_of(text):
    return [word for word in re.split(r"[^\w.'’]+", text) if word]


def tidy(words):
    return ' '.join(word.capitalize() if word.isupper() and len(word) > 2 or word.islower() else word for word in words)


def name_from_file(file_name):
    stem = re.sub(r'[\d_()\[\]-]+', ' ', PurePosixPath(file_name).stem)
    stem = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', stem)
    words = [word for word in words_of(stem) if word.lower().strip('.') not in NOT_A_NAME]
    return tidy(words) if 1 <= len(words) <= 4 else ''


def segments(text):
    return [part.strip() for part in re.split(r'[\n\t|•·]|\s{3,}', text) if part.strip()]


def name_from(text, file_name, email):
    """A short line of only words near the top."""
    guesses = []
    for line in segments(text)[:12]:
        if re.search(r'[@/]|\w\.\w{2}', line):  # An address, never a name.
            continue
        words = words_of(re.sub(r'(?i)^\s*(full\s+)?name\s*[:\-]\s*', '', line))
        plain = re.sub(r"[\s.'’-]", '', ''.join(words))
        if (2 <= len(words) <= 4 and plain.isalpha() and len(line) <= 60 and not CITY.search(line)
                and not {w.lower().strip('.') for w in words} & NOT_A_NAME):
            guesses.append(words)
    from_file = name_from_file(file_name)
    known = f"{from_file} {email.split('@')[0]}".lower()
    # A line that shares a word with the file name or the address is more likely to be the name than just the first line.
    likely = [words for words in guesses if any(len(word) > 2 and word.lower() in known for word in words)]
    if likely:
        return tidy(likely[0])
    # With a sidebar the name comes later. There it has to be all in the file name or the address.
    for line in segments(text)[12:80]:
        words = words_of(line)
        if 2 <= len(words) <= 4 and all(len(word) > 2 and word.isalpha() and word.lower() in known for word in words):
            return tidy(words)
    return tidy(guesses[0]) if guesses else from_file


def phone_from(text):
    mobile = INDIAN_MOBILE.search(text)
    if mobile:
        digits = re.sub(r'\D', '', mobile[1])
        return f'+91 {digits[:5]} {digits[5:]}'
    other = OTHER_PHONE.search(text)
    return other[0] if other else ''


def city_from(text):
    """Where they say they live, or a city in the lines above the first heading. Never the city of a school or an employer."""
    said = re.search(r'(?im)^[^\w\n]*(?:current\s+)?(?:location|city|address|residence)\s*[:\-–]\s*(.+(?:\n.+)?)', text)
    top = []
    for line in [line for line in text.splitlines() if line.strip()][:8]:
        if sections(line + '\nx'):
            break
        if not PLACE.search(line):
            top.append(line)
    contact = '\n'.join(sections(text).get('contact', '').splitlines()[:6])
    for place in (said[1] if said else '', '\n'.join(top), contact):
        city = CITY.search(place)
        if city:
            return city[1].title()
    return ''


# ---------- experience and notice ----------
def months_in(match, end):
    """Months since year 0. A year alone counts from its start."""
    name, number = match[f'{end}_name'], match[f'{end}_number']
    month = MONTHS.index(name.lower()[:3]) if name else int(number) - 1 if number else 0
    return int(match[f'{end}_year']) * 12 + month + (1 if end == 'to' and (name or number) else 0)


def experience_from(text, under_heading, today):
    """What they say, or else the time their full-time jobs cover together. 0 when there are only internships or other work that
    is not full time, and None when nothing is there."""
    others = bool(sections(text).get('internships', '').strip())
    for said in STATED_YEARS.finditer(text):
        before = re.split(r'\n|[.;]\s', text[max(0, said.start() - 200):said.start()])[-1]
        if NOT_FULL_TIME.search(before + said[0]):
            others = True
            continue
        years, months = (said[1], said[2]) if said[1] else (said[3], said[4])
        return round(min(float(years) + int(months or 0) / 12, 60), 1)
    now, jobs = today.year * 12 + today.month - 1, []  # This month is not over.
    lines = under_heading.splitlines()
    periods = [(match, under_heading.count('\n', 0, match.start())) for match in PERIOD.finditer(under_heading)]
    dated = {at for _, at in periods}
    for match, at in periods:
        start, end = months_in(match, 'from'), now if match['now'] else min(months_in(match, 'to'), now)
        if start >= end:
            continue
        if is_full_time(lines, dated, at):
            jobs.append((start, end))
        else:
            others = True
    total, covered = 0, 0
    for start, end in sorted(jobs):  # Two jobs at the same time count once.
        total += max(0, end - max(start, covered))
        covered = max(covered, end)
    if not jobs and others:
        return 0
    return round(total / 12, 1) if 0 < total <= 60 * 12 else None


def is_full_time(lines, dated, at):
    """Whether the job with its dates on line `at` is full time. Its title is on that line, or on a short line beside it."""
    if NOT_FULL_TIME.search(lines[at]):
        return False
    if JOB_TITLE.search(lines[at]):
        return True
    above, _ = lines_beside(lines, dated, at, -1)
    below, shared = lines_beside(lines, dated, at, 1)
    # A line between the dates of two jobs belongs to one of them. The first job shows on which side this resume puts its titles.
    title_above = any(line.strip() for line in lines[:min(dated)])
    near = (above if title_above else []) + ([] if shared and title_above else below)
    return not any(NOT_FULL_TIME.search(line) for line in near)


def lines_beside(lines, dated, at, step):
    """Up to two short lines next to the dates, and whether the dates of another job come right after them."""
    found, place = [], at + step
    while 0 <= place < len(lines) and place not in dated and len(found) < 2:
        line = lines[place].strip()
        if line.startswith(('•', '●', '▪', '-', '*')) or line.endswith('.') or len(line) > 90:
            break
        if line:
            found.append(line)
        place += step
    return found, place in dated


def notice_from(text):
    said = NOTICE.search(text) or AVAILABLE_IN.search(text)
    if said and said[1]:
        return min(int(said[1]) * {'d': 1, 'w': 7, 'm': 30}[said[2][0].lower()], 1095)
    return 0 if said or AT_ONCE.search(text) else None


# ---------- education ----------
def education_from(text, top=''):
    result = marks_from(text)
    # Many write "B.Tech - Computer Science" under their name, and only the university under Education.
    above = marks_from(EMAIL.sub(' ', top)) if top else {}
    place = next((clean(line) for line in text.splitlines() if HIGHER.search(line) and not re.search(r'(?i)\bjunior\b', line)), '')
    for key in ('degree', 'masters'):
        if not result[key] and above.get(key):
            result[key] = above[key] if PLACE.search(above[key]) or (result['degree'] or result['masters']) else ', '.join(filter(None, [above[key], place]))[:200]
    return result


def marks_from(text):
    marks = list(MARK.finditer(text))
    result = dict.fromkeys(MARKS, '')
    for index, mark in enumerate(marks):
        key = mark.lastgroup
        if result[key]:
            continue
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        result[key] = score_near(text, mark, end) if key in ('class_10', 'class_12') else degree_near(text, mark, end)
    return result


def score_near(text, mark, end):
    line_start = text.rfind('\n', 0, mark.start()) + 1
    before = text[line_start:mark.start()]
    score = SCORE.search(text[mark.end():min(end, mark.end() + 200)]) or (None if MARK.search(before) else SCORE.search(before))
    if not score:
        return ''
    return f"{score['percent']}%" if score['percent'] else f"{score['before'] or score['after']} CGPA"


def degree_near(text, mark, end):
    """The degree with its university, without years and marks."""
    lines = [clean(line) for line in text[mark.start():end].splitlines()[:3]]
    result = lines[0]
    if not PLACE.search(result):
        start = text.rfind('\n', 0, mark.start()) + 1
        above = clean(text[text.rfind('\n', 0, max(start - 1, 0)) + 1:max(start - 1, 0)])
        place = next((line for line in [*lines[1:], '' if MARK.search(above) else above] if PLACE.search(line)), '')
        result = ', '.join(filter(None, [result, place]))
    return result[:200].strip()


def skills_from(text):
    """What is listed under Skills, one by one. Sentences and spoken languages are left out."""
    found = {}
    for line in text.splitlines():
        line = re.sub(r'^[^\w(]*[\w &/+-]{2,40}:\s*', '', line[:1000])  # "Databases: MongoDB, PostgreSQL"
        for item in re.split(r'(?:[,;|•·●▪]|\s{3,})(?![^()]*\))', line):
            item = re.sub(r'\s+', ' ', item).strip(' .:*-–—')
            if item and len(item) <= 40 and len(item.split()) <= 4 and item.lower() not in SPOKEN and re.search(r'[A-Za-z]', item) and not re.search(r'@|://|www\.', item):
                found.setdefault(item.lower(), item)
    return list(found.values())[:50]


def clean(line):
    line = SCORE.sub(' ', PERIOD.sub(' ', line))
    line = re.sub(r"(?i)(?:\b" + MONTH_NAME + r"\.?[\s,'’]*)?\b(?:19|20)\d\d\b(?:\s*[-–—]\s*\d{2}\b)?", ' ', line)
    line = re.sub(r'(?i)\b(?:percentage|c?gpa|cpi|score|marks|passing year|year of passing)\b\s*[:\-–]?', ' ', line)
    line = re.sub(r'\(\s*[-–—,/]*\s*\)|\[\s*\]', ' ', line)
    line = re.sub(r'\s*[|•·]\s*', ', ', re.sub(r'\s+', ' ', line))
    line = re.sub(r'\s+,', ',', re.sub(r'(?:,\s*){2,}', ', ', line))
    return line.strip(' ,;:|-–—•·')
