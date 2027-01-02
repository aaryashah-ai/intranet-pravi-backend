"""Every permission, as `area.action`. See docs/CRUD_ACCESS_PLAN.md.

Code uses these names, never the text itself, so a typing mistake fails when the server starts instead of refusing somebody
without a word. What a permission needs beside itself is in the column `permissions.needs`.
"""

PEOPLE_READ = 'people.read'
PEOPLE_CREATE = 'people.create'
PEOPLE_UPDATE = 'people.update'
PEOPLE_DELETE = 'people.delete'
PERSONAL_READ = 'personal_details.read'
PERSONAL_UPDATE = 'personal_details.update'
ROLES_UPDATE = 'user_roles.update'
DEPARTMENTS_READ = 'departments.read'
DEPARTMENTS_CREATE = 'departments.create'
DEPARTMENTS_UPDATE = 'departments.update'
DEPARTMENTS_DELETE = 'departments.delete'
ONBOARDING_READ = 'onboarding.read'
ONBOARDING_CREATE = 'onboarding.create'
ONBOARDING_UPDATE = 'onboarding.update'
ONBOARDING_DELETE = 'onboarding.delete'
VERIFY_JOINERS = 'joiner_verification.update'
ONBOARDING_FORMS_READ = 'onboarding_forms.read'
ONBOARDING_FORMS_CREATE = 'onboarding_forms.create'
ONBOARDING_FORMS_UPDATE = 'onboarding_forms.update'
ONBOARDING_FORMS_DELETE = 'onboarding_forms.delete'
LEAVE_REQUESTS_READ = 'leave_requests.read'
LEAVE_APPROVE = 'leave_approvals.update'
BALANCES_READ = 'leave_balances.read'
BALANCES_UPDATE = 'leave_balances.update'
POLICY_UPDATE = 'leave_policy.update'
LEAVE_TYPES_CREATE = 'leave_types.create'
LEAVE_TYPES_UPDATE = 'leave_types.update'
LEAVE_TYPES_DELETE = 'leave_types.delete'
HOLIDAYS_CREATE = 'holidays.create'
HOLIDAYS_UPDATE = 'holidays.update'
HOLIDAYS_DELETE = 'holidays.delete'
JOBS_READ = 'jobs.read'
JOBS_CREATE = 'jobs.create'
JOBS_UPDATE = 'jobs.update'
JOBS_DELETE = 'jobs.delete'
CANDIDATES_READ = 'candidates.read'
CANDIDATES_CREATE = 'candidates.create'
CANDIDATES_UPDATE = 'candidates.update'
OFFERS_READ = 'offers.read'
OFFERS_CREATE = 'offers.create'
OFFERS_UPDATE = 'offers.update'
ASSIGN_REVIEWS = 'review_assignments.create'
REVIEW = 'my_reviews.update'
INTERVIEWS_READ = 'interviews.read'
INTERVIEWS_CREATE = 'interviews.create'
INTERVIEWS_UPDATE = 'interviews.update'
INTERVIEWS_DELETE = 'interviews.delete'
INTERVIEW = 'my_interview_feedback.create'
CALLS_READ = 'calls.read'
CALLS_CREATE = 'calls.create'
CONFIDENTIAL_READ = 'confidential_feedback.read'
CONFIDENTIAL_UPDATE = 'confidential_feedback.update'
FEEDBACK_FORMS_READ = 'feedback_forms.read'
FEEDBACK_FORMS_UPDATE = 'feedback_forms.update'
TEMPLATES_READ = 'email_templates.read'
TEMPLATES_CREATE = 'email_templates.create'
TEMPLATES_UPDATE = 'email_templates.update'
TEMPLATES_DELETE = 'email_templates.delete'
ASSISTANT_USE = 'assistant.create'
ASSISTANT_USAGE_READ = 'assistant_usage.read'

# What each permission from before is now. Until the old ones are removed, the screens that are online still send them,
# and they are kept in step so that the previous version can be put back.
SPLIT = {
    'people.manage': (PEOPLE_READ, PEOPLE_CREATE, PEOPLE_UPDATE, PEOPLE_DELETE, ROLES_UPDATE, PERSONAL_READ, PERSONAL_UPDATE),
    'departments.manage': (DEPARTMENTS_READ, DEPARTMENTS_CREATE, DEPARTMENTS_UPDATE, DEPARTMENTS_DELETE),
    'onboarding.manage': (ONBOARDING_READ, ONBOARDING_CREATE, ONBOARDING_UPDATE, ONBOARDING_DELETE, VERIFY_JOINERS,
                          ONBOARDING_FORMS_READ, ONBOARDING_FORMS_CREATE, ONBOARDING_FORMS_UPDATE, ONBOARDING_FORMS_DELETE),
    'leave.requests': (LEAVE_REQUESTS_READ,),
    'leave.approve': (LEAVE_APPROVE,),
    'leave.view': (BALANCES_READ,),
    'leave.manage': (BALANCES_READ, BALANCES_UPDATE, POLICY_UPDATE),
    'leave.types': (LEAVE_TYPES_CREATE, LEAVE_TYPES_UPDATE, LEAVE_TYPES_DELETE),
    'holidays.manage': (HOLIDAYS_CREATE, HOLIDAYS_UPDATE, HOLIDAYS_DELETE),
    'jobs.manage': (JOBS_READ, JOBS_CREATE, JOBS_UPDATE, JOBS_DELETE),
    'candidates.manage': (CANDIDATES_READ, CANDIDATES_CREATE, CANDIDATES_UPDATE, OFFERS_READ, OFFERS_CREATE, OFFERS_UPDATE),
    'reviews.assign': (ASSIGN_REVIEWS,),
    'reviews.do': (REVIEW,),
    'interviews.schedule': (INTERVIEWS_READ, INTERVIEWS_CREATE, INTERVIEWS_UPDATE, INTERVIEWS_DELETE),
    'interviews.take': (INTERVIEW,),
    'pay.view': (CALLS_READ,),
    'calls.log': (CALLS_CREATE,),
    'feedback.confidential': (CONFIDENTIAL_READ, CONFIDENTIAL_UPDATE),
    'forms.edit': (FEEDBACK_FORMS_READ, FEEDBACK_FORMS_UPDATE),
    'templates.edit': (TEMPLATES_READ, TEMPLATES_CREATE, TEMPLATES_UPDATE, TEMPLATES_DELETE),
    'ai.use': (ASSISTANT_USE,),
    'ai.manage': (ASSISTANT_USAGE_READ,),
}
OLD = frozenset(SPLIT)
EVERY = frozenset(key for keys in SPLIT.values() for key in keys)
# Only people who may also add people get these two with the old `onboarding.manage`: nobody else could use them.
ONLY_WITH_PEOPLE_CREATE = frozenset({ONBOARDING_CREATE, VERIFY_JOINERS})


def split(keys):
    """The new permissions behind these keys. New ones, and unknown ones, stay as they are."""
    return {new for key in keys for new in SPLIT.get(key, (key,))}


def _spare(new):
    return ONLY_WITH_PEOPLE_CREATE if PEOPLE_CREATE not in new else frozenset()


def with_old(keys):
    """These new permissions, and every old one whose parts are all among them. Gone with the old ones."""
    new = set(keys) - OLD
    return new | {old for old, parts in SPLIT.items() if set(parts) - _spare(new) <= new}


def expand(keys):
    """What holding these keys means while both kinds exist: the new permissions and the old ones in step with them."""
    new = split(keys)
    if 'onboarding.manage' in keys:
        new -= _spare(new) - set(keys)
    return with_old(new)
