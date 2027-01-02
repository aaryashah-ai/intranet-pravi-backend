import io
import json
import time
import zipfile
from datetime import date
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES
from apps.recruitment.resume_details import read_details
from apps.recruitment.resume_text import page_text
from apps.recruitment.services import resume_zips

pytestmark = pytest.mark.django_db
URL = '/api/v1/recruitment/resume-zips/'
TYPES = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" '
         'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')


def pack(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return stream.getvalue()


def docx(*lines):
    body = ''.join(f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in lines)
    return pack({'[Content_Types].xml': TYPES, 'word/document.xml': f'<w:document><w:body>{body}</w:body></w:document>'})


def text_pdf(*lines):
    """A small PDF with real text, written by hand so the tests need no other library."""
    draw = 'BT /F1 12 Tf 72 720 Td ' + ' '.join(f'({line}) Tj 0 -16 Td' for line in lines) + ' ET'
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
               f'<< /Length {len(draw)} >>\nstream\n{draw}\nendstream', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, places = '%PDF-1.4\n', []
    for number, item in enumerate(objects, 1):
        places.append(len(out))
        out += f'{number} 0 obj\n{item}\nendobj\n'
    start = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n' + ''.join(f'{place:010d} 00000 n \n' for place in places)
    return (out + f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF').encode()


ASHA = ('ASHA PATEL', 'Research Analyst', 'asha.patel@mail.test | +91 98765-43210')
RAVI = ('Curriculum Vitae', 'Ravi Kumar Shah', 'Email: Ravi.Shah@mail.test', 'Mobile: 09123456780')


def two_resumes():
    return pack({'Resumes/': '', 'Resumes/Asha_Patel_CV.pdf': text_pdf(*ASHA), 'Resumes/ravi.docx': docx(*RAVI),
                 '__MACOSX/Resumes/._ravi.docx': 'x', 'Resumes/.DS_Store': 'x'})


def as_file(content, name='resumes.zip'):
    return SimpleUploadedFile(name, content, content_type='application/zip')


def read(client, job, content):
    return client.post(f'{URL}read/', {'job_id': job['id'], 'file': as_file(content)})


def add(client, job, content, people, request_id=None, channel='referral'):
    return client.post(URL, {'job_id': job['id'], 'request_id': request_id or str(uuid4()), 'channel': channel,
                             'people': json.dumps(people),
                             'file': as_file(content)})


def person(file='Resumes/Asha_Patel_CV.pdf', full_name='Asha Patel', email='asha.patel@mail.test', **more):
    return {'file': file, 'full_name': full_name, 'email': email, **more}


def count(table):
    return fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']


def test_reading_suggests_details_and_saves_nothing(admin, make_job):
    response = read(admin[1], make_job(), two_resumes())
    assert response.status_code == 200, response.content
    asha, ravi = response.json()['resumes']
    assert asha == {'file': 'Resumes/Asha_Patel_CV.pdf', 'full_name': 'Asha Patel', 'email': 'asha.patel@mail.test',
                    'phone': '+91 98765 43210', 'city': '', 'experience_years': None, 'notice_period_days': None,
                    'class_10': '', 'class_12': '', 'degree': '', 'masters': '', 'skills': [], 'problem': None, 'was_read': True, 'already_applied': False}
    assert (ravi['full_name'], ravi['email'], ravi['phone']) == ('Ravi Kumar Shah', 'ravi.shah@mail.test', '+91 91234 56780')
    assert count('candidates') == count('applications') == count('resumes') == 0


def test_a_scan_and_a_wrong_file_do_not_stop_the_others(admin, make_job, pdf):
    content = pack({'Meera_Joshi.pdf': pdf().read(), 'notes.txt': 'hello', 'broken.pdf': b'not a pdf', 'ravi.docx': docx(*RAVI)})
    scan, notes, broken, ravi = read(admin[1], make_job(), content).json()['resumes']
    assert (scan['full_name'], scan['email'], scan['was_read'], scan['problem']) == ('Meera Joshi', '', False, None)
    assert 'Only PDF' in notes['problem'] and broken['problem']
    assert ravi['email'] == 'ravi.shah@mail.test'


def test_checked_people_are_added_with_resume_referrer_and_no_consent(admin, make_job, manager):
    job, content, request_id = make_job(), two_resumes(), str(uuid4())
    people = [person(phone='+91 98765 43210', referred_by=str(manager[2])),
              person('Resumes/ravi.docx', 'Ravi Shah', 'RAVI.SHAH@mail.test')]
    response = add(admin[1], job, content, people, request_id)
    assert response.status_code == 200, response.content
    assert response.json() == {'added': 2, 'already_applied': []}
    # A lost answer: the same request again adds nobody.
    assert add(admin[1], job, content, people, request_id).json() == response.json()
    assert count('candidates') == count('applications') == count('resumes') == count('resume_contents') == 2
    listed = {row['full_name']: row for row in admin[1].get('/api/v1/recruitment/applications/').json()['items']}
    asha, ravi = listed['Asha Patel'], listed['Ravi Shah']
    assert (asha['step'], asha['channel'], asha['referred_by']) == ('applied', 'referral', str(manager[2]))
    assert (ravi['email'], ravi['referred_by']) == ('ravi.shah@mail.test', None)
    assert count('application_consents') == 0
    resume = admin[1].get(f"/api/v1/recruitment/applications/{asha['id']}/").json()['resumes'][0]
    assert resume['file_name'] == 'Asha_Patel_CV.pdf'
    opened = admin[1].get(f"/api/v1/recruitment/resumes/{resume['id']}/content/")
    body = b''.join(opened.streaming_content) if opened.streaming else opened.content
    assert body == text_pdf(*ASHA)
    kept = json.dumps([fetch_all('SELECT result FROM recruitment_commands'), fetch_all("SELECT new_value FROM audit_events")], default=str)
    assert 'mail.test' not in kept and 'Asha' not in kept
    changed = add(admin[1], job, content, people[:1], request_id)
    assert changed.status_code == 409


def test_a_normal_import_has_no_referrer(admin, make_job, manager):
    job, content, request_id = make_job(), two_resumes(), str(uuid4())
    refused = add(admin[1], job, content, [person(referred_by=str(manager[2]))], channel='import')
    assert refused.status_code == 400 and count('candidates') == 0
    assert add(admin[1], job, content, [person()], channel='email').status_code == 422
    assert add(admin[1], job, content, [person()], request_id, 'import').json() == {'added': 1, 'already_applied': []}
    row = admin[1].get('/api/v1/recruitment/applications/').json()['items'][0]
    assert (row['channel'], row['step'], row['referred_by']) == ('import', 'applied', None)
    assert count('resumes') == 1 and fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='applications.imported'")['n'] == 1
    assert add(admin[1], job, content, [person()], request_id, 'referral').status_code == 409


def test_only_the_listed_files_are_added(admin, make_job):
    assert add(admin[1], make_job(), two_resumes(), [person()]).json()['added'] == 1
    assert count('candidates') == 1


def test_someone_who_applied_before_is_reported_and_keeps_their_details(admin, submit, make_job):
    job, _ = submit(email='asha.patel@mail.test', full_name='Asha P')
    content = two_resumes()
    assert [row['already_applied'] for row in read(admin[1], job, content).json()['resumes']] == [True, False]
    assert add(admin[1], job, content, [person()]).json() == {'added': 0, 'already_applied': ['Asha Patel']}
    assert count('resumes') == 1
    assert add(admin[1], make_job(), content, [person()]).json() == {'added': 1, 'already_applied': []}
    row = fetch_one('SELECT full_name FROM candidates WHERE email_hmac=%s', (CANDIDATES.lookup('email', 'asha.patel@mail.test'),))
    assert row['full_name'] == 'Asha P' and count('candidates') == 1


@pytest.mark.parametrize('people,message', [
    ([], 'between 1 and 50'), ([person(full_name=' ')], 'full name of person 1'), ([person(email='asha')], 'email of Asha Patel'),
    ([person(), person('Resumes/ravi.docx', 'Ravi', 'ASHA.patel@mail.test')], 'Two people have the email'),
    ([person(), person(email='b@mail.test')], 'exactly once'), ([person('other.pdf')], 'another ZIP file'),
    ([person(), person('Resumes/ravi.docx', 'Ravi', 'r@mail.test', referred_by=str(uuid4()))], 'someone who works here'),
    ([person(stage='offer')], 'stage'),
])
def test_a_mistake_in_the_list_adds_nobody(admin, make_job, people, message):
    response = add(admin[1], make_job(), two_resumes(), people)
    assert response.status_code in (400, 422) and message in response.json()['detail'], response.content
    assert count('candidates') == 0


def test_the_referrer_must_still_work_here(admin, make_job, manager):
    job = make_job()
    execute("UPDATE employees SET left_on='2021-01-01' WHERE id=%s", (manager[2],))
    assert add(admin[1], job, two_resumes(), [person(referred_by=str(manager[2]))]).status_code == 400
    assert count('candidates') == 0


@pytest.mark.parametrize('content', [b'', b'not a zip', pack({}), pack({'folder/': ''}), pack({'': 'x'}),
                                     pack({f'{n}.pdf': 'x' for n in range(51)})])
def test_zips_that_are_refused(admin, make_job, content):
    job = make_job()
    assert read(admin[1], job, content).status_code == 400
    assert add(admin[1], job, content, [person()]).status_code == 400


def test_a_zip_with_a_password_is_refused(admin, make_job):
    content = bytearray(pack({'a.pdf': 'x'}))
    content[content.index(b'PK\x01\x02') + 8] |= 1
    response = read(admin[1], make_job(), bytes(content))
    assert response.status_code == 400 and 'password' in response.json()['detail']


def test_size_limits(admin, make_job, monkeypatch):
    job = make_job()
    big = pack({'big.pdf': b'0' * (6 * 1024 * 1024)})
    assert '5 MB' in read(admin[1], job, big).json()['resumes'][0]['problem']
    monkeypatch.setattr(resume_zips, 'MAX_EXPANDED', 5 * 1024 * 1024)
    assert read(admin[1], job, big).status_code == 400
    monkeypatch.setattr('apps.recruitment.middleware.MAX_ZIP_REQUEST', 100)
    assert read(admin[1], job, big).status_code == 413


def test_reading_that_takes_too_long_leaves_the_details_to_hr(admin, make_job, monkeypatch):
    monkeypatch.setattr(resume_zips, 'READING_SECONDS', 0.001)
    asha, _ = read(admin[1], make_job(), two_resumes()).json()['resumes']
    assert (asha['full_name'], asha['email'], asha['was_read'], asha['problem']) == ('Asha Patel', '', False, None)


def test_only_people_who_manage_candidates(staff, make_job, client):
    job, content = make_job(), two_resumes()
    _, reviewer = staff(role='employee', permissions={'reviews.do'})
    for who, status in ((client, 401), (reviewer, 403)):
        assert read(who, job, content).status_code == status
        assert add(who, job, content, [person()]).status_code == status
    _, careful = staff(csrf=True)
    assert read(careful, job, content).status_code == 403
    assert count('candidates') == 0


@pytest.mark.parametrize('lines,file,expected', [
    (('Priya', 'priya@mail.test'), 'Priya Nair - Resume (2).pdf', ('Priya Nair', 'priya@mail.test', '')),
    (('Data Analyst', 'Neel Vyas', 'neelv@mail.test', '+1 415 555 0100'), '1.pdf', ('Neel Vyas', 'neelv@mail.test', '+1 415 555 0100')),
    (('Name: Om Dave', 'hr@example.test', 'om.dave@mail.test', '2019 2020 2021 2022'), 'x.pdf', ('Om Dave', 'om.dave@mail.test', '')),
    (('Tara Iyer | tara@mail.test | linkedin.com/in/tara',), '2.pdf', ('Tara Iyer', 'tara@mail.test', '')),
    (('Pravi College Road', 'Isha Rao'), 'IshaRao.pdf', ('Isha Rao', '', '')),
])
def test_guesses(lines, file, expected):
    found = read_details('\n'.join(lines), file, date(2027, 1, 1), ['example.test'])
    assert (found['full_name'], found['email'], found['phone']) == expected


DETAILS = ('city', 'experience_years', 'notice_period_days', 'class_10', 'class_12', 'degree', 'masters')
FULL = """RAVI KUMAR SHAH
Research Analyst | Ahmedabad, Gujarat | ravi@mail.test
SUMMARY
Analyst who worked with MBA students in Mumbai.
WORK EXPERIENCE
Senior Analyst, Acme Research, Pune          Jul 2022 - Present
Analyst, Beta Labs                           Jan 2020 – Jun 2022
Freelance                                    2021 - 2022
EDUCATION
MBA in Marketing, 2017 - 2019
Gujarat University, CGPA: 8.1/10
B.Com, Mumbai University (2014 - 2017) 72%
Class XII, GSHSEB, 2014, 85.4%
Class X, GSEB, 2012, 91%
NOTICE PERIOD: 2 months
"""
FRESHER = """Isha Rao
Address: 12 Lake Road, Vastrapur
Ahmedabad 380015
About Me
Immediate joiner. I want to be better.
Academic Qualifications
Nirma University
B.Tech in Computer Engineering
2022 - 2026 | 8.7 CGPA
HSC (Science) - 88% | SSC - 9.4 CGPA
Projects
Survey tool, Jan 2025 - Mar 2025
"""


@pytest.mark.parametrize('text,expected', [
    (FULL, ('Ahmedabad', 7.0, 60, '91%', '85.4%', 'B.Com, Mumbai University', 'MBA in Marketing, Gujarat University')),
    (FRESHER, ('Ahmedabad', None, 0, '9.4 CGPA', '88%', 'B.Tech in Computer Engineering, Nirma University', '')),
    ('Om Dave\nTotal Experience: 3 years 6 months\nEducation\nBachelor of Arts, Goa University\nSenior Secondary School 2015 78 %\n'
     'Secondary School 2013 81.25%', ('', 3.5, None, '81.25%', '78%', 'Bachelor of Arts, Goa University', '')),
    ('Neel Vyas\n5+ years of market research experience\nABOUT ME\nBorn on 10th March. Joined on 12th June, up 40%.',
     ('', 5.0, None, '', '', '', '')),
    ('Education\nXII, 2019, 9.2 CGPA\nX, 2017, 9.6 CGPA', ('', None, None, '9.6 CGPA', '9.2 CGPA', '', '')),
    ('', ('', None, None, '', '', '', '')),
])
def test_the_other_details(text, expected):
    found = read_details(text, 'x.pdf', date(2027, 1, 1))
    assert tuple(found[key] for key in DETAILS) == expected


TODAY = date(2027, 1, 1)


@pytest.mark.parametrize('jobs,years', [
    # Only full-time work counts, wherever the title stands.
    ('Acme May 2026 - June 2026\nSoftware Development Intern\n• Built things', 0),
    ('Data Intern, Acme | Jan 2023 - Jun 2023\nAnalyst, Beta | Jul 2023 - Jun 2025', 2),
    ('Acme Jul 2023 - Jun 2025\nData Analyst\n• Reports\nBeta Jan 2023 - Jun 2023\nMarketing Intern\n• Calls', 2),
    ('Data Analyst\nAcme Jul 2023 - Jun 2025\nMarketing Intern\nBeta Jan 2023 - Jun 2023', 2),
    ('Marketing Intern\nBeta Jan 2023 - Jun 2023\nData Analyst\nAcme Jul 2023 - Jun 2025', 2),
    ('Acme Jul 2023 - Jun 2025\nData Analyst\nBeta Jan 2023 - Jun 2023\nMarketing Intern', 2),
    ('Sales Executive (Part-time), Acme, Jan 2022 - Dec 2022', 0),
    ('Freelance Designer, Jan 2022 - Dec 2022\nDesigner, Acme, Jan 2023 - Dec 2023', 1),
    ('Beta Jan 2024 - Dec 2024\nINTERNSHIPS\nAcme Jan 2023 - Jun 2023', 1),
    # Words that only look like an internship.
    ('Internal Auditor, International Bank, Jan 2023 - Dec 2023', 1),
    ('Management Trainee, Acme, Jan 2023 - Dec 2023', 1),
    ('Engineer, Acme, Jan 2023 - Dec 2023\n• Mentored an intern', 1),
])
def test_internships_are_not_experience(jobs, years):
    assert read_details(f'Isha Rao\nWORK EXPERIENCE\n{jobs}', 'x.pdf', TODAY)['experience_years'] == years


@pytest.mark.parametrize('text,years', [
    ('1 year of internship experience', 0), ('Internship experience: 1 year. Total experience: 3 years', 3), ('INTERNSHIPS\nAcme Jan 2023 - Jun 2023', 0),
    ('3 years of experience', 3), ('Nothing about work', None),
])
def test_stated_experience_leaves_out_internships(text, years):
    assert read_details(f'Isha Rao\n{text}', 'x.pdf', TODAY)['experience_years'] == years


@pytest.mark.parametrize('line,degree,masters', [
    ('B.Tech – Information and Communication Technology', 'B.Tech – Information and Communication Technology, Lake University', ''),
    ('B.Tech | Computer Engineering | isha@mail.test', 'B.Tech, Computer Engineering, Lake University', ''),
    ('MBA (Marketing)', '', 'MBA (Marketing), Lake University'),
    ('Contact me', '', ''),
])
def test_a_degree_under_the_name(line, degree, masters):
    found = read_details(f'Isha Rao\n{line}\nEducation\nCity School 2020 - 2021\n10th Grade: 91.60%\nLake University 2023 - 2027\nCPI: 7.45', 'x.pdf', TODAY)
    assert (found['degree'], found['masters'], found['class_10']) == (degree, masters, '91.60%')


def test_the_degree_under_education_wins():
    found = read_details('Isha Rao\nB.Tech - Computer Engineering\nEducation\nB.Com, Goa University', 'x.pdf', TODAY)
    assert found['degree'] == 'B.Com, Goa University'


@pytest.mark.parametrize('text,skills', [
    ('Technical Skills\nLanguages: Python, C++, SQL\nTools: Git, CI/CD (GitHub Actions), Power BI (DAX, M)',
     ['Python', 'C++', 'SQL', 'Git', 'CI/CD (GitHub Actions)', 'Power BI (DAX, M)']),
    ('SKILLS\n• Survey Design\n• Excel | SPSS\n• excel\n• I once wrote a long report about surveys', ['Survey Design', 'Excel', 'SPSS']),
    ('Key Skills\nWorkﬂows, English, Hindi, isha@mail.test', ['Workflows']),
    ('Skills\nExcel\nProjects\nA survey tool', ['Excel']), ('Soft Skills\nTalking', []), ('I like Python', []),
])
def test_skills(text, skills):
    assert read_details(f'Isha Rao\n{text}', 'x.pdf', TODAY)['skills'] == skills


def test_a_sidebar_with_spaced_headings_before_the_name():
    text = ('IR\nC O N TA C T\n+91 98250 12345\nisha.rao@mail.test\nPune, Maharashtra\nS K I L L S\nPolicy Analysis\nPower BI\nL A N G U A G E S\nEnglish\nMarathi\n'
            'Hindi\nIsha Rao\nPolicy Consultant\nW O R K E X P E R I E N C E\nConsultant\nAcme, Mumbai | Jan 2023 - Dec 2024')
    found = read_details(text, 'cv.pdf', TODAY)
    assert (found['full_name'], found['city'], found['experience_years'], found['skills']) == ('Isha Rao', 'Pune', 2, ['Policy Analysis', 'Power BI'])


def test_headings_in_the_margin():
    text = ('Isha Rao\nisha@mail.test / Surat\nExperience HR Executive, Acme\n08/2021 - 07/2024\nHired people.\nHR Intern, Beta\n08/2020 - 07/2021\n'
            'Education MSW, Goa University, 2020\nB.Com, City College, 2018\nSkills Payroll, Labour Law\nLanguages English, Hindi')
    found = read_details(text, 'cv.pdf', TODAY)
    assert (found['experience_years'], found['skills'], found['masters'], found['degree']) == (3, ['Payroll', 'Labour Law'], 'MSW, Goa University', 'B.Com, City College')


@pytest.mark.parametrize('text', ['Isha Rao\nEducation Officer, Acme', 'Isha Rao\nExperience in sales\nSkills to learn'])
def test_a_job_title_is_not_a_heading_in_the_margin(text):
    assert read_details(text, 'cv.pdf', TODAY)['skills'] == []
    assert read_details(text, 'cv.pdf', TODAY)['experience_years'] is None


@pytest.mark.parametrize('text,days', [('Available in 15 days', 15), ('Can join within 2 weeks', 14), ('Available in 3 cities', None), ('Notice period: 30 days. Available in 15 days', 30)])
def test_when_someone_can_join(text, days):
    assert read_details(f'Isha Rao\n{text}', 'x.pdf', TODAY)['notice_period_days'] == days


def test_secondary_with_its_class_in_brackets():
    found = read_details('Isha Rao\nEducation\nSenior Secondary (XII), CBSE, 2010 - 79.4%\nSecondary (X), CBSE, 2008 - 83.2%', 'x.pdf', TODAY)
    assert (found['class_12'], found['class_10']) == ('79.4%', '83.2%')


class Page:
    def __init__(self, text, placed):
        self.text, self.placed = text, placed

    def extract_text(self, extraction_mode='plain'):
        if extraction_mode == 'plain':
            return self.text
        if self.placed is None:
            raise ValueError('damaged')
        return self.placed


def test_a_page_with_all_headings_first_is_read_as_it_looks():
    mixed = 'Isha\tRao\nExperience\nEducation\nJan 2023 - Dec 2024\nB.Com'
    ordered = 'Isha Rao\n\n  Experience\n\n   Jan 2023 - Dec 2024\n  Education\n   B.Com\n'
    assert page_text(Page(mixed, ordered)) == 'Isha Rao\nExperience\nJan 2023 - Dec 2024\nEducation\nB.Com'
    as_it_came = mixed.replace('\t', ' ')
    assert page_text(Page(mixed, None)) == as_it_came
    # Two columns side by side would be mixed up, so then the text stays as it came.
    assert page_text(Page(mixed, 'Isha Rao\nExperience     Education\nJan 2023 - Dec 2024    B.Com')) == as_it_came
    assert page_text(Page('Experience\nAcme\nEducation\nB.Com', None)) == 'Experience\nAcme\nEducation\nB.Com'


def test_strange_text_is_read_quickly():
    for text in ('9 ' * 10_000, 'a.' * 10_000, '2020 - ' * 3_000, 'B.Com ' * 3_000, 'Education\n' * 2_000, '1 years and ' * 1_600, 'Skills\n' + 'a, ' * 6_600, 'Skills\n' + ' ' * 19_000 + '(', 'S K I L L S\n' * 1_600, 'Isha Rao\n' * 2_200, 'Experience Acme\nSkills Excel\n' * 700, 'Skills\n' + '(,' * 9_900,
                 'Experience\n' + 'Jan 2020 - Feb 2021\n' * 900, ' ' * 20_000, '\n' * 20_000):
        started = time.perf_counter()
        read_details(text, 'x.pdf', date(2027, 1, 1))
        assert time.perf_counter() - started < 1, text[:20]


def test_the_other_details_are_saved(admin, make_job):
    more = {'city': 'Ahmedabad', 'experience_years': 3.5, 'notice_period_days': 30, 'class_10': '91%', 'class_12': '85%',
            'degree': 'B.Com, Mumbai University', 'masters': 'MBA', 'skills': ['Excel', 'Power BI']}
    assert add(admin[1], make_job(), two_resumes(), [person(**more)]).json()['added'] == 1
    saved = admin[1].get('/api/v1/recruitment/applications/').json()['items'][0]
    assert {key: saved[key] for key in more} == {**more, 'experience_years': '3.50'}
