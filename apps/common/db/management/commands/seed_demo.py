"""Fill a staging or local database with invented people and records, through the normal services."""
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from ninja.errors import HttpError

from apps.common.db.queries import fetch_all, fetch_one
from apps.common.services.actors import current_actor
from apps.common.services.audit import audited_transaction
from apps.hrms.services import approvals, holidays, requests
from apps.hrms.services.accrual import run_quarterly_credit
from apps.people.services import organization, team_settings
from apps.people.services.common import today
from apps.people.services.users import create_person
from apps.recruitment.api.interview_schemas import Configuration, Question, Round, Schedule
from apps.recruitment.api.workflow_schemas import CallInput, ImportRow, ReviewDecision, StageChange
from apps.recruitment.services import imports, interviews, jobs, screening, workflow

DEPARTMENTS = {'Engineering': 'admin2', 'Research': 'employee3', 'Operations': 'admin1'}
TEAMS = {  # Team: (department, manager)
    'Backend': ('Engineering', 'employee1'), 'Frontend': ('Engineering', 'employee2'),
    'Data Research': ('Research', 'employee3'), 'People and Operations': ('Operations', 'admin1'),
}
PEOPLE = [  # Login, name, role, job title, team, manager, joined. Managers come before their staff.
    ('admin1', 'Rohan Mehta', 'admin', 'Director of Operations', 'People and Operations', None, date(2021, 4, 5)),
    ('admin2', 'Neha Kapoor', 'admin', 'Director of Engineering', 'Backend', None, date(2021, 6, 14)),
    ('hr1', 'Priya Nair', 'hr', 'HR Manager', 'People and Operations', 'admin1', date(2022, 1, 10)),
    ('employee1', 'Arjun Rao', 'employee', 'Engineering Manager', 'Backend', 'admin2', date(2022, 3, 7)),
    ('employee2', 'Kavya Iyer', 'employee', 'Frontend Lead', 'Frontend', 'admin2', date(2022, 7, 18)),
    ('employee3', 'Vikram Singh', 'employee', 'Research Lead', 'Data Research', 'admin1', date(2022, 9, 1)),
    ('employee4', 'Ananya Das', 'employee', 'Backend Engineer', 'Backend', 'employee1', date(2023, 2, 13)),
    ('employee5', 'Kabir Bose', 'employee', 'Backend Engineer', 'Backend', 'employee1', date(2023, 8, 21)),
    ('employee6', 'Meera Joshi', 'employee', 'Frontend Engineer', 'Frontend', 'employee2', date(2023, 11, 6)),
    ('employee7', 'Ishaan Verma', 'employee', 'Frontend Engineer', 'Frontend', 'employee2', date(2024, 4, 15)),
    ('employee8', 'Divya Menon', 'employee', 'Research Analyst', 'Data Research', 'employee3', date(2024, 6, 3)),
    ('employee9', 'Aditya Kulkarni', 'employee', 'Research Analyst', 'Data Research', 'employee3', date(2025, 1, 20)),
    ('employee10', 'Sara Khan', 'employee', 'Operations Executive', 'People and Operations', 'admin1', date(2025, 5, 12)),
]
REVIEWERS = {'employee1', 'employee2'}
HOLIDAYS = [(1, 26, 'Republic Day'), (8, 15, 'Independence Day'), (10, 2, 'Gandhi Jayanti'), (12, 25, 'Christmas')]
JOBS = [  # Address, title, department, hiring manager, status, description
    ('demo-backend-engineer', 'Backend Engineer', 'Engineering', 'employee1', 'open',
     'Build and maintain the internal services used by every team. Python and PostgreSQL experience needed.'),
    ('demo-research-analyst', 'Research Analyst', 'Research', 'employee3', 'open',
     'Collect, check and summarize market data for client reports.'),
    ('demo-operations-associate', 'Operations Associate', 'Operations', 'admin1', 'draft',
     'Support daily office operations and vendor coordination.'),
]
CANDIDATES = [  # Name, city, years, degree, job, stage to reach
    ('Tara Pillai', 'Kochi', 2, 'B.Tech Computer Science', 0, 'applied'),
    ('Nikhil Jain', 'Jaipur', 4, 'B.E. Information Technology', 0, 'in_review'),
    ('Ritu Saxena', 'Pune', 5, 'B.Tech Computer Science', 0, 'shortlisted'),
    ('Farhan Ali', 'Hyderabad', 6, 'MCA', 0, 'screened'),
    ('Sneha Patil', 'Mumbai', 3, 'B.Sc Computer Science', 0, 'interviewing'),
    ('Manav Gupta', 'Delhi', 1, 'BCA', 0, 'rejected'),
    ('Lakshmi Krishnan', 'Chennai', 3, 'M.Sc Statistics', 1, 'applied'),
    ('Dev Malhotra', 'Chandigarh', 2, 'B.A. Economics', 1, 'in_review'),
]
REASON = 'Demo data'


class Command(BaseCommand):
    help = 'Add demo staff, leave and recruitment data to a staging or local database. Does nothing if already added.'

    def handle(self, *args, **options):
        if not (settings.DEBUG or settings.STAGING_LOGIN_CODE):
            raise CommandError('Demo data can only be added to a staging or local database')
        if fetch_one("SELECT 1 AS found FROM users WHERE lower(email) LIKE 'demo.%%' LIMIT 1", ()):
            self.stdout.write('Demo data is already there; nothing was changed.')
            return
        owner = fetch_one("""SELECT id FROM users WHERE role = 'super_admin' AND is_active
            ORDER BY created_at LIMIT 1""")
        if owner is None:
            raise CommandError('Create the super admin first with bootstrap_super_admin')
        self.owner = self.actor(owner['id'])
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
        teams = {name: organization.create_team(self.owner, {
            'name': name, 'department_id': departments[department], 'parent_team_id': None, 'manager_id': None,
        })['id'] for name, (department, _) in TEAMS.items()}
        self.users, self.employees = {}, {}
        domain = settings.GOOGLE_ALLOWED_DOMAINS[0] if settings.GOOGLE_ALLOWED_DOMAINS else ''
        for number, (login, name, role, title, team, manager, joined) in enumerate(PEOPLE, 1):
            person = create_person(
                self.owner, email=f'demo.{login}@{domain}', name=name, role=role,
                permissions={'reviews.do': True, 'interviews.take': True} if login in REVIEWERS else {},
                employee={
                    'job_title': title, 'joined_on': joined, 'team_id': teams[team],
                    'manager_id': self.employees.get(manager), 'phone': f'+91 00000 {number:05}',
                    'personal_email': f'{login}@example.com', 'date_of_birth': date(1985 + number, number % 12 + 1, 10),
                    'address': f'{number} Demo Street, Mumbai', 'emergency_contact_name': 'Demo Contact',
                    'emergency_contact_phone': f'+91 00000 {number + 100:05}',
                })
            self.users[login] = person['id']
            self.employees[login] = fetch_one('SELECT id FROM employees WHERE user_id = %s', (person['id'],))['id']
        for name, head in DEPARTMENTS.items():
            organization.patch_department(self.owner, departments[name], {'head_id': self.employees[head]})
        for name, (_, manager) in TEAMS.items():
            organization.patch_team(self.owner, teams[name], {'manager_id': self.employees[manager]})
        # Two teams differ from the company rule, so testers can compare what teammates see.
        team_settings.patch_team(self.owner, teams['Backend'], {'member_leave_view': 'details'})
        team_settings.patch_team(self.owner, teams['Data Research'], {'member_leave_view': 'none'})
        self.departments = departments

    def add_leave(self):
        existing = {row['day'] for row in fetch_all('SELECT day FROM holidays')}
        for year in (self.today.year, self.today.year + 1):
            for month, day, name in HOLIDAYS:
                if date(year, month, day) not in existing:
                    holidays.create_holiday(self.owner, day=date(year, month, day), name=name)
        self.days_off = {row['day'] for row in fetch_all('SELECT day FROM holidays')}
        for quarter in range(1, (self.today.month - 1) // 3 + 2):
            run_quarterly_credit(self.owner, period=f'{self.today.year}-Q{quarter}')

        def ask(login, start, days, reason='', **options):
            end = start + timedelta(days=days - 1)
            return requests.submit_leave_request(self.actor(self.users[login]), from_day=start, to_day=end,
                                                 reason=reason, **options)['id']

        away = ask('employee5', self.today, 5, 'Family function')
        approvals.approve_leave_request(self.actor(self.users['employee1']), request_id=away, decision_note='Enjoy')
        trip = ask('employee6', self.working_day(10), 3, 'Travelling home')
        approvals.approve_leave_request(self.actor(self.users['employee2']), request_id=trip)
        refused = ask('employee8', self.working_day(5), 2, 'Personal work')
        approvals.reject_leave_request(self.actor(self.users['employee3']), request_id=refused,
                                       decision_note='Client report is due that week')
        dropped = ask('employee9', self.working_day(15), 2, 'Short trip')
        requests.cancel_leave_request(self.actor(self.users['employee9']), request_id=dropped, note='Plans changed')
        ask('employee4', self.working_day(7), 2, 'Medical appointment')
        ask('employee7', self.working_day(12), 1, 'Bank work')
        ask('employee1', self.working_day(20), 3, 'Vacation')
        ask('hr1', self.working_day(8), 2, 'Family visit')
        # Later than every request above. add_people gives each month a birthday.
        birthday = self.working_day(25)
        login = next(row[0] for number, row in enumerate(PEOPLE, 1) if number % 12 + 1 == birthday.month)
        ask(login, birthday, 1, leave_type='birthday')

    def add_recruitment(self):
        hr = self.actor(self.users['hr1'])
        created = []
        for slug, title, department, manager, status, description in JOBS:
            job = jobs.create(hr, {
                'slug': slug, 'title': title, 'department_id': self.departments[department], 'location': 'Mumbai',
                'description': description, 'hiring_manager_id': self.employees[manager], 'status': status})
            if status == 'open':
                jobs.patch_channel(hr, job['id'], 'career_page', {'status': 'live'})
            created.append(job['id'])

        applications = {}
        for index in {row[4] for row in CANDIDATES}:
            rows = [(number, ImportRow(
                full_name=name, email=f"{name.lower().replace(' ', '.')}@example.com", phone=f'+91 00000 {number + 200:05}',
                city=city, experience_years=years, notice_period_days=30, degree=degree).model_dump(), None)
                for number, (name, city, years, degree, job, _) in enumerate(CANDIDATES, 2) if job == index]
            imports.persist(hr, created[index], uuid4(), False, rows, f'demo-{index}')
        for row in fetch_all("""SELECT a.id, c.full_name FROM applications a JOIN candidates c ON c.id = a.candidate_id
                WHERE a.job_id = ANY(%s)""", (created,)):
            applications[row['full_name']] = row['id']

        def reopen(name):
            workflow.manual_stage(hr, applications[name], StageChange(request_id=uuid4(), stage='applied', reason=REASON))

        # New applications wait in "applied" until a main reviewer is set; later ones go straight to review.
        for name, *_, stage in CANDIDATES:
            if stage == 'applied':
                reopen(name)
        workflow.patch_settings(self.owner, {'main_reviewer_id': self.employees['employee1'],
                                             'helper_reviewer_id': self.employees['employee2'], 'screening_call': True})
        reviewer = self.actor(self.users['employee1'])
        for name, *_, stage in CANDIDATES:
            if stage == 'applied':
                continue
            reopen(name)
            if stage == 'in_review':
                continue
            review = fetch_one("SELECT id FROM reviews WHERE application_id = %s AND status = 'pending'",
                               (applications[name],))
            workflow.decide(reviewer, review['id'], ReviewDecision(
                request_id=uuid4(), decision='not_shortlist' if stage == 'rejected' else 'shortlist',
                reason='Not enough experience for this role' if stage == 'rejected' else 'Good match for the role'))
            if stage in ('screened', 'interviewing'):
                screening.log_call(hr, applications[name], CallInput(
                    request_id=uuid4(), outcome='connected', current_pay=900000, expected_pay=1200000,
                    notice_period_days=30, work_mode='Hybrid', recommendation='proceed', notes='Clear communication'))

        if not interviews.configuration(self.owner)['rounds']:
            interviews.configure(self.owner, Configuration(reminder_time=time(10), rounds=[
                Round(name=name, questions=[
                    Question(id=uuid4(), label=label, kind='rating'),
                    Question(id=uuid4(), label='What stood out?', kind='written'),
                ]) for name, label in (('Technical', 'Technical skills'), ('Team fit', 'Communication'))]))
        starts = datetime.combine(self.working_day(2), time(11), tzinfo=interviews.LOCAL)
        for name, *_, stage in CANDIDATES:
            if stage == 'interviewing':
                interviews.schedule(hr, applications[name], Schedule(
                    request_id=uuid4(), round=1, panel_ids=[self.employees['employee1'], self.employees['employee2']],
                    starts_at=starts, ends_at=starts + timedelta(hours=1)))
