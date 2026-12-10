"""One owner-selected official arXiv subject, with immutable paper revisions."""
from datetime import datetime, timezone

TERMS = 'https://info.arxiv.org/help/api/tou.html'
SUBJECTS = ('cs.AI', 'cs.LG', 'cs.CR')


def registration_form():
    return ('<h3>arXiv subject</h3><form method="post" action="/sources/arxiv">'
            '<label>Subject<select name="subject">' + ''.join(
                f'<option>{subject}</option>' for subject in SUBJECTS) + '</select></label>'
            f'<p>One subject, polled daily. <a href="{TERMS}">arXiv terms</a>. '
            'Discovery retains metadata; selected papers use their retained abstract for analysis.</p>'
            '<label><input type="checkbox" name="approved" value="yes" required>'
            'I approve the arXiv terms and this subject feed.</label><button>Enable arXiv</button></form>')


def post(connection, fields):
    if set(fields) != {'subject', 'approved'} or any(len(value) != 1 for value in fields.values()):
        raise ValueError('Submit each arXiv field once.')
    subject = fields['subject'][0]
    if subject not in SUBJECTS or fields['approved'] != ['yes']:
        raise ValueError('Approve the arXiv terms and select a supported subject.')
    url = f'https://rss.arxiv.org/atom/{subject}'
    connection.execute('BEGIN IMMEDIATE')
    existing = connection.execute("SELECT url FROM discovery_sources WHERE kind='arxiv'").fetchone()
    if existing and existing[0] != url:
        raise ValueError('Only one arXiv subject may be enabled.')
    now = datetime.now(timezone.utc).isoformat()
    connection.execute("INSERT OR IGNORE INTO discovery_sources (name,url,terms_url,kind,interval,keywords,approved_at,next_poll) VALUES (?,?,?,'arxiv',86400,'',?,?)",
                       (f'arXiv {subject}', url, TERMS, now, now))
    return '/sources'
