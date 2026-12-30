"""The steps a candidate goes through, and every move between them.

This is the only place that says what may follow what. The database lists the same names in
applications_step_check. "conducted" is not stored: it is a scheduled interview whose end time has passed.
"""
from typing import Literal, get_args

Step = Literal[
    'applied',
    'shortlist_pending', 'shortlisted',
    'screening_pending', 'screened', 'approval_pending',
    'schedule_pending', 'scheduled', 'conducted', 'feedback_pending', 'feedback_submitted',
    'call_pending', 'called', 'offer_sent', 'on_hold',
    'accepted', 'offer_rejected', 'did_not_join',
    'rejected', 'withdrawn',
]
STEPS = get_args(Step)
INTERVIEW = ('schedule_pending', 'scheduled', 'conducted', 'feedback_pending', 'feedback_submitted')
CLOSED = ('rejected', 'withdrawn')
FINISHED = (*CLOSED, 'offer_rejected', 'did_not_join')
MAX_ROUNDS = 6

NEXT = {
    'applied': {'shortlist_pending', 'rejected', 'withdrawn'},
    'shortlist_pending': {'shortlisted', 'rejected', 'withdrawn'},
    # Nobody waits here: the manager's yes leads straight on to screening. The history shows both.
    'shortlisted': {'screening_pending'},
    'screening_pending': {'screened', 'rejected', 'withdrawn'},
    'screened': {'approval_pending', 'rejected', 'withdrawn'},
    # The approver said yes, or no: then HR decides what happens next.
    'approval_pending': {'schedule_pending', 'screened', 'rejected', 'withdrawn'},
    'schedule_pending': {'scheduled', 'withdrawn'},
    'scheduled': {'schedule_pending', 'feedback_pending', 'feedback_submitted'},
    'feedback_pending': {'feedback_submitted'},
    'feedback_submitted': {'schedule_pending', 'call_pending', 'on_hold', 'rejected', 'withdrawn'},
    'call_pending': {'called', 'offer_rejected', 'on_hold'},
    'called': {'offer_sent', 'offer_rejected'},
    'offer_sent': {'accepted', 'offer_rejected'},
    'on_hold': {'schedule_pending', 'scheduled', 'call_pending', 'rejected', 'withdrawn'},
    'accepted': {'did_not_join'},
    'offer_rejected': set(),
    'did_not_join': set(),
    # Only back to the step they left.
    'rejected': set(),
    'withdrawn': set(),
}

# What HR may pick from a list. Everything else happens through its own action:
# a review, a screening call, an approval, a booking, feedback, an offer call, an offer email or an answer.
BY_HAND = {
    'applied': {'rejected', 'withdrawn'},
    'shortlist_pending': {'withdrawn'},
    'screening_pending': {'rejected', 'withdrawn'},
    'screened': {'rejected', 'withdrawn'},
    'approval_pending': {'rejected', 'withdrawn'},
    'schedule_pending': {'withdrawn'},
    'feedback_submitted': {'schedule_pending', 'call_pending', 'on_hold', 'rejected', 'withdrawn'},
    # Until the candidate was told, the offer can still wait.
    'call_pending': {'on_hold'},
    'on_hold': {'schedule_pending', 'call_pending', 'rejected', 'withdrawn'},
}
