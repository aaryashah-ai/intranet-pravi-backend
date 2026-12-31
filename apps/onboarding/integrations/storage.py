"""Where the encrypted files of new joiners are: S3 in live mode, the test database in practice mode.

Callers encrypt before they save. Names are random, so S3 shows neither a person nor the kind of document.
"""
from uuid import uuid4

from django.conf import settings

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.onboarding.configuration import live
from apps.recruitment.integrations.http import ProviderError

PREFIX = 'onboarding/'


def new_key():
    return PREFIX + uuid4().hex


def client(cleanup=False):
    # Imported here, because only live mode needs the library.
    import boto3
    from botocore.config import Config
    key, secret = ((settings.DOCUMENTS_CLEANUP_KEY_ID, settings.DOCUMENTS_CLEANUP_KEY_SECRET) if cleanup
                   else (settings.DOCUMENTS_KEY_ID, settings.DOCUMENTS_KEY_SECRET))
    return boto3.client('s3', region_name=settings.DOCUMENTS_REGION, aws_access_key_id=key, aws_secret_access_key=secret,
                        config=Config(connect_timeout=5, read_timeout=20, retries={'max_attempts': 2}))


def ask(operation, cleanup=False, **values):
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        return getattr(client(cleanup), operation)(Bucket=settings.DOCUMENTS_BUCKET, **values)
    except (BotoCoreError, ClientError) as exc:
        # The text of the error can contain the bucket and the key.
        raise ProviderError('documents_unavailable') from exc


def save(key, content):
    if live():
        ask('put_object', Key=key, Body=content, ServerSideEncryption='AES256', ContentType='application/octet-stream')
    else:
        execute('INSERT INTO stored_files (storage_key,content) VALUES (%s,%s)', (key, content))


def read(key):
    if live():
        return ask('get_object', Key=key)['Body'].read()
    row = fetch_one('SELECT content FROM stored_files WHERE storage_key=%s', (key,))
    if row is None:
        raise ProviderError('documents_unavailable')
    return bytes(row['content'])


def delete(key):
    if live():
        ask('delete_object', cleanup=True, Key=key)
    else:
        execute('DELETE FROM stored_files WHERE storage_key=%s', (key,))


def saved_before(moment):
    """Names of all files saved before this moment, to find those that no record knows."""
    if not live():
        return [row['storage_key'] for row in fetch_all('SELECT storage_key FROM stored_files WHERE saved_at<%s', (moment,))]
    keys, values = [], {'Prefix': PREFIX}
    while True:
        page = ask('list_objects_v2', cleanup=True, **values)
        keys += [item['Key'] for item in page.get('Contents', ()) if item['LastModified'] < moment]
        if not page.get('IsTruncated'):
            return keys
        values['ContinuationToken'] = page['NextContinuationToken']
