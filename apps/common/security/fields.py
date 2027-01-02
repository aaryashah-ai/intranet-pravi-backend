"""Which columns are encrypted. Query modules seal values on write and open rows on read."""
from dataclasses import dataclass, field
from datetime import date

from . import crypto


@dataclass(frozen=True)
class EncryptedTable:
    table: str
    columns: dict  # Plain column name -> function turning decrypted text back into its API type.
    indexes: dict = field(default_factory=dict)  # Plain column name -> blind index column.
    once_plain: bool = True  # Rows from before encryption still have a readable column next to the encrypted one.

    @property
    def stored(self):
        return (*(f'{column}_enc' for column in self.columns), *self.indexes.values())

    def seal(self, row_id, values):
        """Return the encrypted columns, and blind indexes, for one row."""
        sealed = {}
        for column in self.columns:
            value = values.get(column)
            sealed[f'{column}_enc'] = None if value is None else crypto.encrypt(
                str(value), table=self.table, column=column, row_id=row_id)
        for column, index in self.indexes.items():
            value = values.get(column)
            sealed[index] = None if value is None else crypto.blind_index(value, field=f'{self.table}.{column}')
        return sealed

    def open(self, row, *, id_key='id'):
        """Replace encrypted columns with readable values. Rows not yet migrated keep their plain value."""
        if row is None:
            return None
        for column, convert in self.columns.items():
            token = row.pop(f'{column}_enc')
            if token is not None:
                row[column] = convert(crypto.decrypt(token, table=self.table, column=column, row_id=row[id_key]))
            elif not self.once_plain:
                row[column] = None
        for index in self.indexes.values():
            row.pop(index, None)
        return row

    def lookup(self, column, value):
        return crypto.blind_index(value, field=f'{self.table}.{column}')


EMPLOYEES = EncryptedTable('employees', {
    'phone': str, 'personal_email': str, 'date_of_birth': date.fromisoformat, 'address': str,
    'emergency_contact_name': str, 'emergency_contact_relation': str, 'emergency_contact_phone': str, 'blood_group': str,
    'wedding_date': date.fromisoformat,
}, {'personal_email': 'personal_email_hmac'})
CANDIDATES = EncryptedTable('candidates', {'email': str, 'phone': str}, {'email': 'email_hmac'})
SCREENING_CALLS = EncryptedTable('screening_calls', {
    'current_pay': int, 'current_pay_variable': int, 'expected_pay': int, 'expected_pay_variable': int,
    'notes': str, 'other_offers': str, 'reason_for_moving': str,
})
# Not in TABLES: conversations are deleted after 30 days, so an old key is needed for that long and no re-encryption.
AI_CONVERSATIONS = EncryptedTable('ai_conversations', {'title': str})
AI_MESSAGES = EncryptedTable('ai_messages', {'body': str})
AI_DRAFTS = EncryptedTable('ai_drafts', {'values': str})
# Kept as long as the candidate's details, so these do move to new keys.
AI_SUMMARIES = EncryptedTable('ai_summaries', {'body': str}, once_plain=False)
ONBOARDINGS = EncryptedTable('onboardings', {'contact_email': str, 'first_password': str}, {'contact_email': 'contact_email_hmac'},
                             once_plain=False)
ONBOARDING_ANSWERS = EncryptedTable('onboarding_answers', {'value': str}, once_plain=False)
TABLES = (EMPLOYEES, CANDIDATES, SCREENING_CALLS, ONBOARDINGS, ONBOARDING_ANSWERS, AI_SUMMARIES)
