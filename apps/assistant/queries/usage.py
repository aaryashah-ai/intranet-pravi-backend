from apps.common.db.queries import execute, fetch_all, fetch_one


def take_question(user_id, day, limit):
    """Counts one question, or returns None when there are none left today."""
    return fetch_one("""INSERT INTO ai_usage AS u (user_id,day,questions,minute_questions) VALUES (%s,%s,1,1)
        ON CONFLICT (user_id,day) DO UPDATE SET questions=u.questions+1,
            minute_from=CASE WHEN u.minute_from > now() - interval '1 minute' THEN u.minute_from ELSE now() END,
            minute_questions=CASE WHEN u.minute_from > now() - interval '1 minute' THEN u.minute_questions+1 ELSE 1 END
        WHERE u.questions<%s RETURNING questions""", (user_id, day, limit))


def this_minute(user_id, day):
    row = fetch_one("""SELECT minute_questions FROM ai_usage
        WHERE user_id=%s AND day=%s AND minute_from > now() - interval '1 minute'""", (user_id, day))
    return row['minute_questions'] if row else 0


def used(user_id, day):
    row = fetch_one('SELECT questions FROM ai_usage WHERE user_id=%s AND day=%s', (user_id, day))
    return row['questions'] if row else 0


def add_tokens(user_id, day, sent, received):
    execute('UPDATE ai_usage SET input_tokens=input_tokens+%s,output_tokens=output_tokens+%s WHERE user_id=%s AND day=%s',
            (sent, received, user_id, day))


def log(user_id, tool, outcome, record_id=None):
    execute('INSERT INTO ai_tool_calls (user_id,tool,outcome,record_id) VALUES (%s,%s,%s,%s)', (user_id, tool, outcome, record_id))


def by_day():
    return fetch_all("""SELECT day,COUNT(*) FILTER (WHERE questions>0) AS people,SUM(questions) AS questions,
        SUM(input_tokens) AS input_tokens,SUM(output_tokens) AS output_tokens FROM ai_usage
        WHERE day > current_date - 30 GROUP BY day ORDER BY day DESC""")


def by_tool():
    return fetch_all("""SELECT tool,COUNT(*) FILTER (WHERE outcome='ok') AS ok,COUNT(*) FILTER (WHERE outcome='refused') AS refused,
        COUNT(*) FILTER (WHERE outcome='failed') AS failed FROM ai_tool_calls WHERE at > now() - interval '30 days'
        GROUP BY tool ORDER BY COUNT(*) DESC,tool""")
