# snickr

A Slack-like collaboration system built as the final project for **CS-GY 6083: Principles of Database Systems** at NYU Tandon. Users can create workspaces, invite members, create channels (public / private / direct), and exchange messages, all backed by a relational schema designed in the first part of the project.

## Features

- **Authentication**: register, log in, log out, edit nickname
- **Workspaces**: create, invite members (admin-only), promote members to admin, remove members, delete the entire workspace (cascading transaction)
- **Channels**: three types backed by the same table with a `type` enum
  - **Public**: self-join from a sidebar list of all available public channels
  - **Private**: invitation-only; only the channel creator can invite
  - **Direct (DM)**: created with the recipient selected from a workspace-member dropdown; exactly two members
- **Messages**: post, read in chronological order, search across all accessible content
- **Invitations**: respond to workspace and channel invitations from the profile page
- **Security**: parameterized SQL throughout (psycopg2 `%s` placeholders), Jinja2 auto-escaping for XSS defense, server-side authorization on every route
- **Concurrency**: multi-step operations wrapped in transactions with explicit commit / rollback
- **Bookmarkable URLs**: workspace, channel, and search-result pages all use query strings or path segments that can be saved and returned to

## Tech stack

| Layer | Choice |
|---|---|
| Backend | Python 3 + Flask |
| Database driver | psycopg2 (parameterized queries) |
| Templates | Jinja2 (auto-escapes by default) |
| Password hashing | werkzeug.security |
| Database | PostgreSQL 16 |

## Project structure

```
snickr/
├── app.py              # All Flask routes and DB logic (~1000 lines)
├── templates/
│   ├── base.html              # Shared layout + flash toast
│   ├── login.html             # Login form
│   ├── register.html          # Registration form
│   ├── dashboard.html         # Main chat UI (sidebar + messages + invite/DM forms)
│   ├── profile.html           # Pending invitations, message history, edit nickname
│   ├── workspace_info.html    # Member tables + admin actions
│   └── search.html            # Search results
├── sql/
│   ├── schema.sql             # Database schema (8 tables + indexes + constraints)
│   └── sample_data.sql        # Optional: 6 users, 2 workspaces, 5 channels, 13 messages
├── README.md           # This file
└── .gitignore
```

## Running locally

### 1. Create a PostgreSQL database

Create an empty database named `snickr`.

### 2. Load the schema (and optionally the sample data)

```bash
psql -h <host> -p <port> -U <user> -d snickr -f sql/schema.sql
psql -h <host> -p <port> -U <user> -d snickr -f sql/sample_data.sql   # optional
```

The schema is required. Sample data is optional and prefills demo accounts and workspaces.

### 3. Configure the connection in `app.py`

Edit the `get_db_connection()` function at the top of `app.py` and fill in your database's parameters:

```python
def get_db_connection():
    conn = psycopg2.connect(
        host='localhost',
        port=5432,            # whatever port your PostgreSQL listens on
        database='snickr',    # your database name
        user='postgres',      # your DB username
        password='...'        # your DB password
    )
    return conn
```

### 4. Install Python dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install flask psycopg2-binary werkzeug
```

### 5. Run the app

```bash
python app.py
```

Open <http://localhost:5000> in a browser.

## Security notes

- **SQL injection**: every query uses `%s` placeholders bound by psycopg2. No string concatenation, no f-string interpolation into SQL.
- **XSS**: all dynamic output uses Jinja2's `{{ ... }}`, which auto-escapes HTML. No `|safe` or `Markup()` is used anywhere.
- **Authorization**: each route validates `session['user_id']` and re-checks DB-level permissions before performing privileged operations (admin checks, channel creator checks, workspace membership checks).
- **Privacy**: direct URL access to non-joined channels returns no message content; the access check happens before any query against `messages`.
- **Transactions**: multi-row changes (create channel + add member, accept invitation + insert membership, delete workspace with cascade, remove member with cascade) are wrapped in `try / commit / rollback`.

