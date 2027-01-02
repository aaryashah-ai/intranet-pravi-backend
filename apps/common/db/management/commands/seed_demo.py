"""Fill a staging or local database with invented people and records, through the normal services."""
from datetime import date, datetime, time, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from ninja.errors import HttpError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.services.actors import current_actor
from apps.common.services.audit import audited_transaction
from apps.hrms.queries.documents import insert_document
from apps.hrms.services import approvals, holidays, requests, special_days
from apps.hrms.services.accrual import run_leave_credit
from apps.hrms.services.leave_rules import calculate_working_days
from apps.people.services import organization
from apps.people.services.common import today
from apps.people.services.employees import create_employee, patch_employee
from apps.people.services.users import create_person
from apps.recruitment.api.interview_schemas import Configuration, Question, Round, Schedule
from apps.recruitment.api.workflow_schemas import (
    ApprovalDecision, ApprovalRequest, CallInput, ImportRow, ReviewDecision, ReviewShare, SelectedAssignment,
)
from apps.recruitment.services import imports, interviews, jobs, screening, workflow

DEPARTMENTS = {'Delivery': 'admin2', 'Strategy': 'admin2', 'Operations': 'admin1'}
TEAMS = {  # Team: (department, manager)
    'Governance Practice': ('Delivery', 'manager1'), 'Campaigns and Design': ('Strategy', 'manager2'),
    'People and Operations': ('Operations', 'admin1'),
}
OWNER = ('owner', None, 'super_admin', 'Managing Director', 'People and Operations', None,
         date(2020, 1, 6), date(1980, 5, 19), 'O+')
PEOPLE = [  # Login, name, role, job title, team, manager, joined, born, blood group. Managers come before their staff.
    ('admin1', 'Rohan Mehta', 'admin', 'Director of Operations', 'People and Operations', 'owner',
     date(2021, 4, 5), date(1984, 2, 11), 'B+'),
    ('admin2', 'Neha Kapoor', 'admin', 'Director of Delivery and Strategy', 'Governance Practice', 'owner',
     date(2021, 6, 14), date(1986, 9, 23), 'A+'),
    ('hr1', 'Priya Nair', 'hr', 'HR Manager', 'People and Operations', 'admin1',
     date(2022, 1, 10), date(1989, 4, 7), 'O-'),
    # A manager is someone other people report to, not a role.
    ('manager1', 'Arjun Rao', 'employee', 'Governance Practice Manager', 'Governance Practice', 'admin2',
     date(2022, 3, 7), date(1988, 7, 15), 'AB+'),
    ('manager2', 'Kavya Iyer', 'employee', 'Strategy Manager', 'Campaigns and Design', 'admin2',
     date(2022, 7, 18), date(1990, 11, 4), 'B+'),
    ('employee1', 'Ananya Das', 'employee', 'Senior Associate', 'Governance Practice', 'manager1',
     date(2023, 2, 13), date(1996, 1, 28), 'O+'),
    ('employee2', 'Kabir Bose', 'employee', 'Associate', 'Governance Practice', 'manager1',
     date(2023, 8, 21), date(1995, 6, 9), 'A-'),
    ('employee3', 'Meera Joshi', 'employee', 'Campaign Analyst', 'Campaigns and Design', 'manager2',
     date(2023, 11, 6), date(1997, 3, 17), 'B-'),
    ('employee4', 'Ishaan Verma', 'employee', 'Design Associate', 'Campaigns and Design', 'manager2',
     date(2024, 4, 15), date(1998, 8, 26), 'A+'),
    ('employee5', 'Sara Khan', 'employee', 'Operations Executive', 'People and Operations', 'admin1',
     date(2025, 5, 12), date(1999, 10, 13), 'O+'),
]
REVIEWERS = {'manager1', 'manager2'}
HOLIDAYS = [(1, 26, 'Republic Day'), (8, 15, 'Independence Day'), (10, 2, 'Gandhi Jayanti'), (12, 25, 'Christmas')]
# Earlier leave in the current year. Login, month, day, working days (0.5 is half a day), status, reason, days asked in
# advance, and optionally a note from the manager and the name of a document. A day off moves to the next working day.
HISTORY = [
    ('employee1', 2, 16, 2, 'approved', 'Cousin\'s wedding in Surat', 21),
    ('employee1', 4, 9, 1, 'approved', 'Fever', 0, None, 'medical-certificate.pdf'),
    ('employee1', 5, 22, 3, 'rejected', 'Short holiday', 6, 'The client review is that week. Please pick later dates'),
    ('employee1', 6, 12, 3, 'approved', 'Short holiday', 18, 'Enjoy'),
    ('employee1', 8, 20, 0.5, 'approved', 'Passport appointment', 7, None, 'appointment-letter.pdf'),
    ('employee1', 11, 9, 2, 'approved', 'Diwali at home', 30),
    ('employee2', 1, 19, 1, 'approved', 'House move', 10),
    ('employee2', 3, 5, 2, 'approved', 'Stomach infection', 0, 'Get well soon', 'doctors-note.pdf'),
    ('employee2', 7, 3, 2, 'approved', 'Trip to Udaipur', 25),
    ('employee2', 9, 15, 1, 'cancelled', 'Family visit', 12),
    ('employee2', 10, 21, 0.5, 'approved', 'Bank work', 3),
    ('employee3', 2, 5, 1, 'approved', 'Migraine', 0),
    ('employee3', 4, 24, 2, 'approved', 'Friend\'s wedding', 28),
    ('employee3', 6, 25, 4, 'rejected', 'Holiday in Himachal', 9, 'Survey fieldwork runs that week'),
    ('employee3', 7, 23, 4, 'approved', 'Holiday in Himachal', 24, 'Have a good trip'),
    ('employee3', 11, 18, 0.5, 'approved', 'Dentist', 4, None, 'dental-appointment.pdf'),
    ('employee4', 1, 8, 1, 'approved', 'Cold and fever', 0),
    ('employee4', 3, 27, 2, 'approved', 'College reunion in Pune', 20),
    ('employee4', 5, 14, 0.5, 'approved', 'Driving licence test', 5),
    ('employee4', 8, 6, 2, 'cancelled', 'Trekking weekend', 15),
    ('employee4', 9, 21, 3, 'approved', 'Parents\' anniversary', 26),
    ('employee5', 2, 26, 1, 'approved', 'Family function', 9),
    ('employee5', 5, 4, 3, 'approved', 'Minor surgery', 5, 'Take care and rest well', 'hospital-letter.pdf'),
    ('employee5', 7, 30, 1, 'rejected', 'Personal work', 1, 'Month-end closing. Please ask earlier next time'),
    ('employee5', 10, 26, 2, 'approved', 'Visit to Bhopal', 21),
    ('manager1', 3, 12, 2, 'approved', 'School admission of my child', 14),
    ('manager1', 6, 18, 4, 'approved', 'Family holiday in Kerala', 40),
    ('manager1', 10, 7, 1, 'approved', 'Viral fever', 0, None, 'medical-certificate.pdf'),
    ('manager2', 1, 29, 2, 'approved', 'Family function', 16),
    ('manager2', 5, 27, 0.5, 'approved', 'Eye check-up', 4),
    ('manager2', 8, 26, 3, 'approved', 'Raksha Bandhan and travel', 27),
    ('manager2', 12, 3, 1, 'rejected', 'Personal work', 3, 'The strategy workshop is that day'),
    ('hr1', 4, 16, 2, 'approved', 'Sister\'s engagement', 19),
    ('hr1', 9, 10, 1, 'approved', 'Not feeling well', 0),
    ('admin1', 5, 18, 5, 'approved', 'Family holiday', 45),
    ('admin1', 11, 26, 0.5, 'approved', 'Property registration', 6),
    ('admin2', 2, 19, 2, 'approved', 'Travel to Mumbai', 12),
    ('admin2', 10, 15, 3, 'approved', 'Family holiday', 33),
]
JOBS = [  # Address, title, department, hiring manager, status, description
    ('demo-governance-practice', 'Associate/Sr. Associate - Governance Practice', 'Delivery', 'manager1', 'open',
     'Experience: 4–7 years. Work with clients on governance projects: study how a programme runs, find what holds it '
     'back, and turn the findings into clear reports and plans that teams can carry out.'),
    ('demo-campaign-analyst', 'Campaign Analyst', 'Strategy', 'manager2', 'open',
     'Experience: 5–8 years. Plan campaigns and measure how they perform. Bring survey, media and field data together '
     'and explain to clients what to change next.'),
    ('demo-design-associate', 'Design Associate', 'Strategy', 'manager2', 'open',
     'Experience: 2–4 years. Design reports, presentations and campaign material that make research easy to '
     'understand. A portfolio of print and digital work is needed.'),
]
CANDIDATES = [  # Name, city, years, degree, job, step to reach
    ('Tara Pillai', 'Surat', 4, 'MBA', 0, 'applied'),
    ('Nikhil Jain', 'Jaipur', 5, 'Master of Public Policy', 0, 'shortlist_pending'),
    ('Zoya Siddiqui', 'Lucknow', 4, 'MA Public Administration', 0, 'screening_pending'),
    ('Ritu Saxena', 'Vadodara', 6, 'MA Political Science', 0, 'screening_pending'),
    ('Arnav Desai', 'Surat', 5, 'MBA', 0, 'screened'),
    ('Farhan Ali', 'Hyderabad', 6, 'MBA Marketing', 1, 'schedule_pending'),
    ('Sneha Patil', 'Mumbai', 5, 'MA Mass Communication', 1, 'scheduled'),
    ('Manav Gupta', 'Delhi', 1, 'BA Economics', 0, 'rejected'),
    ('Lakshmi Krishnan', 'Chennai', 3, 'B.Des Communication Design', 2, 'applied'),
    ('Dev Malhotra', 'Ahmedabad', 2, 'BFA Applied Arts', 2, 'shortlist_pending'),
]
# The interview feedback form Pravi uses. Overall, the verdict and the confidential choice are part of every form.
FEEDBACK_FORM = [
    *((label, 'agreement') for label in (
        'The candidate was able to communicate his/her thoughts clearly',
        'The candidate was able to structure his/her thoughts',
        'The candidate demonstrated the ability to break down complex problems into manageable components',
        'The candidate demonstrated good awareness of current affairs',
        'The candidate carries himself/herself in a professional manner',
        'The candidate demonstrated confidence and composure during the interaction',
        'The candidate maintained clarity and brevity in communication',
        'The candidate is a cultural fit in terms of the organisation’s work environment and expectations',
        'The candidate can potentially build a long-term career at Pravi')),
    ('Background', 'written'),
    ('Observations', 'written'),
]
# In the order candidates reach them. Each candidate walks through every step up to theirs.
PATH = ('applied', 'shortlist_pending', 'screening_pending', 'screened', 'approval_pending', 'schedule_pending', 'scheduled')


def demo_letter(text):
    """A one-page PDF with one line of text."""
    writer = PdfWriter()
    page = writer.add_blank_page(595, 842)
    font = DictionaryObject({NameObject(key): NameObject(value) for key, value in (
        ('/Type', '/Font'), ('/Subtype', '/Type1'), ('/BaseFont', '/Helvetica'))})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    line = DecodedStreamObject()
    line.set_data(f'BT /F1 16 Tf 60 760 Td ({text}) Tj ET'.encode())
    page[NameObject('/Contents')] = writer._add_object(line)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


class Command(BaseCommand):
    help = 'Add demo staff, leave and recruitment data to a staging or local database. Does nothing if already added.'

    def add_arguments(self, parser):
        parser.add_argument('--history', action='store_true',
                            help='Only add the earlier leave of this year, to demo staff that are already there')

    def handle(self, *args, **options):
        if not (settings.DEBUG or settings.STAGING_LOGIN_CODE):
            raise CommandError('Demo data can only be added to a staging or local database')
        if options['history']:
            with transaction.atomic():
                self.today = today()
                self.stdout.write(self.style.SUCCESS(f'Added {self.add_history()} earlier leave requests.'))
            return
        if fetch_one("SELECT 1 AS found FROM users WHERE lower(email) LIKE 'demo.%%' AND role <> 'super_admin' LIMIT 1", ()):
            self.stdout.write('Demo data is already there; nothing was changed.')
            return
        owner = fetch_one("""SELECT id, email FROM users WHERE role = 'super_admin' AND is_active
            ORDER BY created_at LIMIT 1""")
        if owner is None:
            raise CommandError('Create the super admin first with bootstrap_super_admin')
        self.owner = self.actor(owner['id'])
        self.owner_is_demo = owner['email'].lower().startswith('demo.')
        try:
            with transaction.atomic():
                self.seed()
        except HttpError as exc:
            raise CommandError(f'Nothing was added: {exc}') from exc
        self.stdout.write(self.style.SUCCESS(f'Added {len(PEOPLE)} demo people with leave and recruitment data.'))

    @staticmethod
    def actor(user_id):
        return current_actor(SimpleNamespace(id=user_id))

    @audited_transaction
    def seed(self):
        self.today = today()
        self.add_people()
        self.add_leave()
        self.add_history()
        self.add_recruitment()

    def working_day(self, after):
        """Return the working day this many working days from today, or from the next one if today is off."""
        day = self.today
        while True:
            if day.weekday() < 5 and day not in self.days_off:
                if after == 0:
                    return day
                after -= 1
            day += timedelta(days=1)

    def add_people(self):
        departments = {name: organization.create_department(self.owner, {'name': name, 'head_id': None})['id']
                       for name in DEPARTMENTS}
        self.users, self.employees = {}, {}
        domain = settings.GOOGLE_ALLOWED_DOMAINS[0] if settings.GOOGLE_ALLOWED_DOMAINS else ''
        # A real super admin's own record is never touched.
        people = [OWNER, *PEOPLE] if self.owner_is_demo else PEOPLE
        for number, (login, name, role, title, team, manager, joined, born, blood_group) in enumerate(people, 1):
            employee = {
                'job_title': title, 'joined_on': joined,
                'manager_id': self.employees.get(manager), 'phone': f'+91 90000 {number:05}',
                'personal_email': f'{login}@example.com', 'date_of_birth': born, 'blood_group': blood_group,
                'address': f'{number} Demo Street, Ahmedabad', 'emergency_contact_name': 'Demo Contact', 'emergency_contact_relation': 'Father',
                'emergency_contact_phone': f'+91 90000 {number + 100:05}',
            }
            if role == 'super_admin':
                self.users[login] = self.owner.id
                create_employee(self.owner, user_id=self.owner.id, values=employee)
            else:
                self.users[login] = create_person(
                    self.owner, email=f'demo.{login}@{domain}', name=name, role=role,
                    permissions={P.REVIEW: True, P.INTERVIEW: True} if login in REVIEWERS else {},
                    employee=employee)['id']
            self.employees[login] = fetch_one('SELECT id FROM employees WHERE user_id = %s', (self.users[login],))['id']
        for name, head in DEPARTMENTS.items():
            organization.patch_department(self.owner, departments[name], {'head_id': self.employees[head]})
        # A team needs its manager, so the people come first.
        teams = {name: organization.create_team(self.owner, {
            'name': name, 'department_id': departments[department], 'parent_team_id': None,
            'manager_id': self.employees[manager],
        })['id'] for name, (department, manager) in TEAMS.items()}
        for login, _, _, _, team, *_ in people:
            patch_employee(self.owner, self.employees[login], {'team_id': teams[team]})
        self.departments = departments

    def add_leave(self):
        existing = {row['day'] for row in fetch_all('SELECT day FROM holidays')}
        for year in (self.today.year, self.today.year + 1):
            for month, day, name in HOLIDAYS:
                if date(year, month, day) not in existing:
                    holidays.create_holiday(self.owner, day=date(year, month, day), name=name)
        self.days_off = {row['day'] for row in fetch_all('SELECT day FROM holidays')}
        for quarter in range(1, (self.today.month - 1) // 3 + 2):
            run_leave_credit(self.owner, period=f'{self.today.year}-Q{quarter}')

        def ask(login, start, days, reason, day_part='full', uploads=()):
            end = start + timedelta(days=days - 1)
            return requests.submit_leave_request(self.actor(self.users[login]), from_day=start, to_day=end,
                                                 day_part=day_part, reason=reason, uploads=uploads)['id']

        away = ask('employee2', self.today, 5, 'Family function')
        approvals.approve_leave_request(self.actor(self.users['manager1']), request_id=away, decision_note='Enjoy')
        trip = ask('employee3', self.working_day(10), 3, 'Travelling home')
        approvals.approve_leave_request(self.actor(self.users['manager2']), request_id=trip)
        refused = ask('employee4', self.working_day(5), 2, 'Personal work')
        approvals.reject_leave_request(self.actor(self.users['manager2']), request_id=refused,
                                       decision_note='A client presentation is due that week')
        dropped = ask('employee5', self.working_day(15), 2, 'Short trip')
        requests.cancel_leave_request(self.actor(self.users['employee5']), request_id=dropped, note='Plans changed')
        letter = SimpleUploadedFile(
            'appointment-letter.pdf', demo_letter('Demo document: appointment letter from the clinic'))
        ask('employee1', self.working_day(7), 2, 'Medical appointment', uploads=[letter])
        ask('employee4', self.working_day(12), 1, 'Bank work', 'first_half')
        ask('manager1', self.working_day(20), 3, 'Vacation')
        ask('hr1', self.working_day(8), 2, 'Family visit')
        for employee_id in self.employees.values():
            for year in (self.today.year, self.today.year + 1):
                try:
                    special_days.credit_special_day(self.owner, employee_id=employee_id, year=year)
                except HttpError:
                    pass  # On a weekend, or the person is already on leave.

    def add_history(self):
        """Leave from earlier this year. The leave services refuse past dates, so this writes the rows itself.

        Nobody is notified. Adding it again changes nothing. Early in a year there is little or nothing to add.
        """
        staff = {row['login']: row for row in fetch_all("""
            SELECT split_part(split_part(u.email, '@', 1), '.', 2) AS login, e.id, e.user_id, e.joined_on, e.manager_id,
                m.user_id AS manager_user_id
            FROM employees e JOIN users u ON u.id = e.user_id JOIN employees m ON m.id = e.manager_id
            WHERE u.email LIKE 'demo.%%'""", ())}
        added = 0
        for login, month, day, length, status, reason, ahead, *more in HISTORY:
            person = staff.get(login)
            note, document = (*more, None, None)[:2]
            if person is None:
                continue
            start = date(self.today.year, month, day)
            off = requests.days_off(person['id'], start, start + timedelta(days=30))
            while start.weekday() >= 5 or start in off:
                start += timedelta(days=1)
            end = start
            while calculate_working_days(start, end, off).working_days < length:
                end += timedelta(days=1)
            if end >= self.today or start < person['joined_on'] or fetch_one(
                    'SELECT 1 AS found FROM leave_requests WHERE employee_id = %s AND from_day <= %s AND to_day >= %s LIMIT 1',
                    (person['id'], end, start)):
                continue
            part = 'full' if length >= 1 else 'first_half' if day % 2 else 'second_half'
            asked = datetime.combine(start - timedelta(days=ahead), time(9, 10 + day), tzinfo=interviews.LOCAL)
            decided = None if status == 'cancelled' else asked + timedelta(hours=26 if ahead else 2)
            request = fetch_one("""
                INSERT INTO leave_requests (employee_id, from_day, to_day, day_part, days, reason, status, approver_id,
                    decided_by, decision_note, requested_at, decided_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (person['id'], start, end, part, length, reason, status, person['manager_id'],
                 decided and person['manager_user_id'], note, asked, decided))
            if status == 'approved':
                execute("""
                    INSERT INTO leave_entries (employee_id, days, kind, request_id, note, created_by, created_at)
                    VALUES (%s, %s, 'leave_taken', %s, %s, %s, %s)""",
                    (person['id'], -length, request['id'], f'Approved leave ({start} to {end})',
                     person['manager_user_id'], decided))
            if document:
                insert_document(request_id=request['id'], file_name=document, mime_type='application/pdf',
                                content=demo_letter(f'Demo document: {reason}'), uploaded_by=person['user_id'])
            added += 1
        return added

    def add_recruitment(self):
        hr = self.actor(self.users['hr1'])
        created = []
        for slug, title, department, manager, status, description in JOBS:
            job = jobs.create(hr, {
                'slug': slug, 'title': title, 'department_id': self.departments[department], 'location': 'Ahmedabad',
                'description': description, 'hiring_manager_id': self.employees[manager], 'status': status})
            if status == 'open':
                jobs.patch_channel(hr, job['id'], 'career_page', {'status': 'live'})
            created.append(job['id'])

        applications = {}
        for index in {row[4] for row in CANDIDATES}:
            rows = [(number, ImportRow(
                full_name=name, email=f"{name.lower().replace(' ', '.')}@example.com", phone=f'+91 90000 {number + 200:05}',
                city=city, experience_years=years, notice_period_days=30, degree=degree).model_dump(), None)
                for number, (name, city, years, degree, job, _) in enumerate(CANDIDATES, 2) if job == index]
            imports.persist(hr, created[index], uuid4(), False, rows, f'demo-{index}')
        for row in fetch_all("""SELECT a.id, c.full_name FROM applications a JOIN candidates c ON c.id = a.candidate_id
                WHERE a.job_id = ANY(%s)""", (created,)):
            applications[row['full_name']] = row['id']

        if not interviews.configuration(self.owner)['rounds']:
            interviews.configure(self.owner, Configuration(reminder_time=time(10), rounds=[
                Round(name=f'Round {number}', questions=[Question(id=uuid4(), label=label, kind=kind) for label, kind in FEEDBACK_FORM])
                for number in (1, 2, 3)]))

        def walk(name, manager, target):
            """Take one candidate through the normal actions until they reach their step."""
            reached = PATH.index('shortlist_pending' if target == 'rejected' else target)
            if reached >= 1:
                workflow.assign_selected(hr, SelectedAssignment(request_id=uuid4(), shares=[
                    ReviewShare(reviewer_id=self.employees[manager], application_ids=[applications[name]])]))
            if reached >= 2 or target == 'rejected':
                review = fetch_one("SELECT id FROM reviews WHERE application_id = %s AND status = 'pending'",
                                   (applications[name],))
                workflow.decide(self.actor(self.users[manager]), review['id'], ReviewDecision(
                    request_id=uuid4(), decision='not_shortlist' if target == 'rejected' else 'shortlist',
                    reason='Not enough experience for this role' if target == 'rejected' else 'Good match for the role'))
            if reached >= 3:
                screening.log_call(hr, applications[name], CallInput(
                    request_id=uuid4(), outcome='connected', current_pay=900000, expected_pay=1200000,
                    notice_period_days=30, work_mode='Hybrid', recommendation='proceed', notes='Clear communication'))
            if reached >= 4:
                workflow.request_approval(hr, ApprovalRequest(
                    request_id=uuid4(), application_ids=[applications[name]], approver_id=self.employees[manager]))
            if reached >= 5:
                workflow.decide_approval(self.actor(self.users[manager]), applications[name],
                                         ApprovalDecision(request_id=uuid4(), decision='approved'))
            if reached >= 6:
                starts = datetime.combine(self.working_day(2), time(11), tzinfo=interviews.LOCAL)
                interviews.schedule(self.owner, applications[name], Schedule(
                    request_id=uuid4(), round=1, panel_ids=[self.employees['manager1'], self.employees['manager2']],
                    starts_at=starts, ends_at=starts + timedelta(hours=1)))

        for name, *_, job, step in CANDIDATES:
            walk(name, JOBS[job][3], step)
