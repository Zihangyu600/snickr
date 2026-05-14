from flask import Flask, render_template, request, redirect, url_for, session, flash
import psycopg2
from psycopg2.extras import RealDictCursor
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
# Secret key used to sign user sessions; should be a random complex string in production
app.secret_key = 'super_secret_snickr_key'


# --- Database connection helper ---
def get_db_connection():
    conn = psycopg2.connect(
        host='localhost',
        port=5433,           # Host port mapped by the snickr-pg Docker container
        database='snickr',
        user='postgres',
        password='postgres'
    )
    return conn


# --- Route: home (redirect to login or dashboard) ---
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


# --- Route: register ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        # Read submitted form fields
        email = request.form['email']
        username = request.form['username']
        nickname = request.form['nickname']
        password = request.form['password']

        # Hash the password before storing (maps to password_hash in our schema)
        hashed_password = generate_password_hash(password)

        conn = get_db_connection()
        cur = conn.cursor()
        try:
            # Security: always use %s placeholders so psycopg2 parameterizes them and prevents SQL injection
            cur.execute(
                "INSERT INTO users (email, username, nickname, password_hash) VALUES (%s, %s, %s, %s)",
                (email, username, nickname, hashed_password)
            )
            conn.commit()
            flash('Registration successful! Please log in.', 'success')
            return redirect(url_for('login'))
        except psycopg2.IntegrityError:
            conn.rollback()
            flash('Error: Email or Username already exists.', 'danger')
        finally:
            cur.close()
            conn.close()

    return render_template('register.html')


# --- Route: login ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        conn = get_db_connection()
        # RealDictCursor returns rows as dicts (e.g. user['username']), more convenient
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("SELECT * FROM users WHERE username = %s", (username,))
        user = cur.fetchone()

        cur.close()
        conn.close()

        # Verify the user exists and the password hash matches
        #if user and user['password_hash'] == password:
        if user and check_password_hash(user['password_hash'], password):
            # Store user_id in the session to indicate logged-in state
            session['user_id'] = user['user_id']
            session['username'] = user['username']
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password', 'danger')

    return render_template('login.html')


# --- Route: logout ---
@app.route('/logout')
def logout():
    session.pop('user_id', None)
    session.pop('username', None)
    return redirect(url_for('login'))


# --- Route: workspaces list (only for logged-in users) ---
# --- Route: main view (Dashboard) ---
@app.route('/dashboard')
def dashboard():
    # Redirect to login if not authenticated
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    # Read selected workspace and channel IDs from the URL (supports bookmarks)
    ws_id = request.args.get('ws_id', type=int)
    ch_id = request.args.get('ch_id', type=int)

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 1. Fetch all workspaces the current user belongs to
    cur.execute("""
                SELECT w.workspace_id, w.name
                FROM workspaces w
                         JOIN workspace_members wm ON w.workspace_id = wm.workspace_id
                WHERE wm.user_id = %s
                ORDER BY w.name
                """, (user_id,))
    workspaces = cur.fetchall()

    # If URL has no ws_id, default to the user's first workspace
    if not ws_id and workspaces:
        ws_id = workspaces[0]['workspace_id']

    channels = []
    workspace_users = []
    if ws_id:
        # 2. Fetch channels in the current workspace:
        #    - Joined channels: show all (public/private/direct)
        #    - Not joined: show only public ones, paired with a [Join] button (self-join)
        #    is_member is used by the template to distinguish styles (joined vs dimmed)
        #    display_name: for direct channels, show the other member's username (instead of dm-x-y internal name)
        cur.execute("""
                    SELECT c.channel_id, c.name, c.type,
                           (cm.user_id IS NOT NULL) AS is_member,
                           CASE WHEN c.type = 'direct' THEN
                               (SELECT u.username
                                FROM channel_members cm2
                                JOIN users u ON u.user_id = cm2.user_id
                                WHERE cm2.channel_id = c.channel_id AND cm2.user_id != %s
                                LIMIT 1)
                           ELSE c.name END AS display_name
                    FROM channels c
                    LEFT JOIN channel_members cm
                           ON cm.channel_id = c.channel_id AND cm.user_id = %s
                    WHERE c.workspace_id = %s
                      AND (cm.user_id IS NOT NULL OR c.type = 'public')
                    ORDER BY is_member DESC, c.type, c.name
                    """, (user_id, user_id, ws_id))
        channels = cur.fetchall()

        # 2b. Fetch other workspace members (used by the DM dropdown in the sidebar)
        cur.execute("""
                    SELECT u.username FROM workspace_members wm
                    JOIN users u ON u.user_id = wm.user_id
                    WHERE wm.workspace_id = %s AND wm.user_id != %s
                    ORDER BY u.username
                    """, (ws_id, user_id))
        workspace_users = cur.fetchall()

    # If URL has no ch_id, default to the first joined channel; if none joined, select nothing
    if not ch_id:
        joined = [c for c in channels if c['is_member']]
        if joined:
            ch_id = joined[0]['channel_id']

    messages = []
    if ch_id:
        # 3a. Authorization: user must be a member of the channel to read messages.
        #     Prevents accessing a non-joined channel directly via URL (especially private channels).
        cur.execute("""
                    SELECT 1 FROM channel_members
                    WHERE channel_id = %s AND user_id = %s
                    """, (ch_id, user_id))
        if cur.fetchone():
            # 3b. Core query (Project 1 Query 5): fetch all messages in this channel with sender info (nickname + username)
            cur.execute("""
                        SELECT m.message_id, m.posted_at, u.username, u.nickname, m.body
                        FROM messages m
                                 JOIN users u ON u.user_id = m.sender_user_id
                        WHERE m.channel_id = %s
                        ORDER BY m.posted_at ASC
                        """, (ch_id,))
            messages = cur.fetchall()
        else:
            # Not a member: clear selection so the frontend hides the message form and the message list
            ch_id = None

    # 4. Fetch metadata about the current channel (e.g. whether to show [Invite] button)
    #    For direct channels, display_name uses the other user's username (consistent with the sidebar)
    current_channel = None
    if ch_id:
        cur.execute("""
                    SELECT c.channel_id, c.name, c.type, c.created_by,
                           CASE WHEN c.type = 'direct' THEN
                               (SELECT u.username
                                FROM channel_members cm2
                                JOIN users u ON u.user_id = cm2.user_id
                                WHERE cm2.channel_id = c.channel_id AND cm2.user_id != %s
                                LIMIT 1)
                           ELSE c.name END AS display_name
                    FROM channels c WHERE c.channel_id = %s
                    """, (user_id, ch_id))
        current_channel = cur.fetchone()

    cur.close()
    conn.close()

    # Bundle the data and pass to the template
    return render_template('dashboard.html',
                           workspaces=workspaces, active_ws_id=ws_id,
                           channels=channels, active_ch_id=ch_id,
                           messages=messages, current_channel=current_channel,
                           workspace_users=workspace_users)


# --- Route: send a message (handles form submission) ---
@app.route('/send_message', methods=['POST'])
def send_message():
    if 'user_id' not in session: return redirect(url_for('login'))

    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    ch_id = request.form.get('ch_id')
    body = request.form.get('body')

    if ch_id and body.strip():  # Ensure the body is not empty
        conn = get_db_connection()
        cur = conn.cursor()
        # Insert the message; rely on the DB default to fill posted_at
        cur.execute("""
                    INSERT INTO messages (channel_id, sender_user_id, body)
                    VALUES (%s, %s, %s)
                    """, (ch_id, user_id, body))
        conn.commit()
        cur.close()
        conn.close()

    # After sending, reload the page while staying in the current channel
    return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))


# --- Route: join a public channel (self-join, per P1 spec:
#       "Any user in the workspace can join any public channel") ---
@app.route('/join_channel', methods=['POST'])
def join_channel():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    ch_id = request.form.get('ch_id')
    ws_id = request.form.get('ws_id')

    if not ch_id:
        return redirect(url_for('dashboard'))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # A single SQL that validates three conditions at once:
        #   (1) the channel exists
        #   (2) the channel is of type 'public' (private/direct cannot be self-joined)
        #   (3) the user is a member of the workspace
        # WHERE EXISTS skips insertion if any condition fails; ON CONFLICT prevents duplicate-membership errors.
        cur.execute("""
                    INSERT INTO channel_members (channel_id, user_id)
                    SELECT %s, %s
                    WHERE EXISTS (
                        SELECT 1 FROM channels c
                        JOIN workspace_members wm
                          ON wm.workspace_id = c.workspace_id
                        WHERE c.channel_id = %s
                          AND c.type = 'public'
                          AND wm.user_id = %s
                    )
                    ON CONFLICT DO NOTHING
                    """, (ch_id, user_id, ch_id, user_id))

        if cur.rowcount > 0:
            conn.commit()
            flash('Joined channel successfully!', 'success')
        else:
            # Possible reasons: channel does not exist / not public / user is not a workspace member / already a member
            conn.rollback()
            flash('Unable to join: channel not found, not public, or you lack permission.', 'danger')
    except Exception as e:
        conn.rollback()
        flash('Error joining channel.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))


# --- Route: invite a user to a private channel (only the channel creator can send, per P1 spec:
#       "Private channels can only be joined by ... users invited by the channel creator") ---
@app.route('/invite_to_channel', methods=['POST'])
def invite_to_channel():
    if 'user_id' not in session: return redirect(url_for('login'))

    inviter_id = session['user_id']
    ch_id = request.form.get('ch_id')
    invitee_username = request.form.get('username')

    if not (ch_id and invitee_username):
        return redirect(url_for('dashboard'))

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    ws_id = None
    try:
        # Check 1: current user must be the channel creator
        cur.execute("SELECT created_by, workspace_id FROM channels WHERE channel_id = %s", (ch_id,))
        ch = cur.fetchone()
        if not ch or ch['created_by'] != inviter_id:
            flash('Only the channel creator can invite people.', 'danger')
            return redirect(url_for('dashboard', ch_id=ch_id))
        ws_id = ch['workspace_id']

        # Check 2: invitee must exist
        cur.execute("SELECT user_id FROM users WHERE username = %s", (invitee_username,))
        invitee = cur.fetchone()
        if not invitee:
            flash(f'User "{invitee_username}" does not exist.', 'danger')
            return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))

        # Check 3: invitee must be a member of the workspace (P1 assumption)
        cur.execute("""
                    SELECT 1 FROM workspace_members
                    WHERE workspace_id = %s AND user_id = %s
                    """, (ws_id, invitee['user_id']))
        if not cur.fetchone():
            flash(f'"{invitee_username}" is not a member of this workspace.', 'danger')
            return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))

        # Check 4: invitee must not already be a channel member
        cur.execute("""
                    SELECT 1 FROM channel_members
                    WHERE channel_id = %s AND user_id = %s
                    """, (ch_id, invitee['user_id']))
        if cur.fetchone():
            flash(f'"{invitee_username}" is already a member of this channel.', 'warning')
            return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))

        # All checks passed: insert the invitation row
        cur.execute("""
                    INSERT INTO channel_invitations (channel_id, invitee_user_id, invited_by, status)
                    VALUES (%s, %s, %s, 'pending')
                    """, (ch_id, invitee['user_id'], inviter_id))
        conn.commit()
        flash(f'Invitation sent to {invitee_username}!', 'success')

    except psycopg2.IntegrityError:
        # PK (channel_id, invitee_user_id) conflict: this user has already been invited before
        conn.rollback()
        flash(f'An invitation to "{invitee_username}" already exists.', 'warning')
    except Exception:
        conn.rollback()
        flash('Error sending channel invitation.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))


# --- Route: respond to a channel invitation (accept / decline) ---
@app.route('/respond_channel_invite', methods=['POST'])
def respond_channel_invite():
    if 'user_id' not in session: return redirect(url_for('login'))

    user_id = session['user_id']
    ch_id = request.form.get('ch_id')
    action = request.form.get('action')  # 'accept' or 'decline'
    new_status = 'accepted' if action == 'accept' else 'declined'

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Transaction step 1: update invitation status (restricted to status='pending' to prevent double responses)
        cur.execute("""
                    UPDATE channel_invitations
                    SET status = %s
                    WHERE channel_id = %s AND invitee_user_id = %s AND status = 'pending'
                    """, (new_status, ch_id, user_id))

        if cur.rowcount == 0:
            conn.rollback()
            flash('Invitation not found or already responded.', 'warning')
            return redirect(url_for('profile'))

        # Transaction step 2: if accept, insert into channel_members
        if action == 'accept':
            cur.execute("""
                        INSERT INTO channel_members (channel_id, user_id)
                        VALUES (%s, %s) ON CONFLICT DO NOTHING
                        """, (ch_id, user_id))

        conn.commit()
        flash(f'Channel invitation {new_status}.', 'success')
    except Exception:
        conn.rollback()
        flash('Error responding to channel invitation.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('profile'))


# --- Route: global search (Project 1 Query 7) ---
@app.route('/search')
def search():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    # Read the keyword query string, e.g. /search?keyword=perpendicular
    keyword = request.args.get('keyword', '')

    results = []
    if keyword:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Core SQL: multi-table join with strict checks against channel_members and workspace_members
        search_query = """
                       SELECT m.message_id, \
                              w.name     AS workspace, \
                              c.name     AS channel,
                              u.username AS author, \
                              u.nickname AS author_nickname, \
                              m.posted_at, \
                              m.body
                       FROM messages m
                                JOIN channels c ON c.channel_id = m.channel_id
                                JOIN workspaces w ON w.workspace_id = c.workspace_id
                                JOIN users u ON u.user_id = m.sender_user_id
                                JOIN channel_members cm ON cm.channel_id = c.channel_id AND cm.user_id = %s
                                JOIN workspace_members wm ON wm.workspace_id = w.workspace_id AND wm.user_id = %s
                       WHERE m.body ILIKE %s
                       ORDER BY m.posted_at DESC \
                       """

        # ILIKE needs %-wrapping for fuzzy matching
        like_keyword = f"%{keyword}%"

        # Three parameters bound via %s placeholders: parameterized to prevent SQL injection
        cur.execute(search_query, (user_id, user_id, like_keyword))
        results = cur.fetchall()

        cur.close()
        conn.close()

    # Render the search results page
    return render_template('search.html', results=results, keyword=keyword)


# --- Route: create a channel (demonstrates database transactions) ---
@app.route('/create_channel', methods=['POST'])
def create_channel():
    # 1. Authorization: redirect non-logged-in users to login
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    channel_name = request.form.get('channel_name')
    channel_type = request.form.get('channel_type')

    if not (ws_id and channel_name):
        return redirect(url_for('dashboard', ws_id=ws_id))

    # ============ Direct (DM) branch: treat channel_name as the recipient's username ============
    if channel_type == 'direct':
        recipient_username = channel_name
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            # Verify the recipient exists
            cur.execute("SELECT user_id FROM users WHERE username = %s", (recipient_username,))
            recipient = cur.fetchone()
            if not recipient:
                flash(f'User "{recipient_username}" does not exist.', 'danger')
                return redirect(url_for('dashboard', ws_id=ws_id))
            recipient_id = recipient['user_id']

            # Cannot DM yourself
            if recipient_id == user_id:
                flash("Can't DM yourself.", 'warning')
                return redirect(url_for('dashboard', ws_id=ws_id))

            # Recipient must be a member of the same workspace
            cur.execute("""
                        SELECT 1 FROM workspace_members
                        WHERE workspace_id = %s AND user_id = %s
                        """, (ws_id, recipient_id))
            if not cur.fetchone():
                flash(f'"{recipient_username}" is not a member of this workspace.', 'danger')
                return redirect(url_for('dashboard', ws_id=ws_id))

            # Generate the actual DM channel name: dm-{smaller_id}-{larger_id}; sorting ensures uniqueness
            u1, u2 = sorted([int(user_id), int(recipient_id)])
            dm_name = f'dm-{u1}-{u2}'

            # Check whether the DM already exists
            cur.execute("""
                        SELECT channel_id FROM channels
                        WHERE workspace_id = %s AND name = %s AND type = 'direct'
                        """, (ws_id, dm_name))
            existing = cur.fetchone()
            if existing:
                flash(f'You already have a DM with {recipient_username}.', 'warning')
                return redirect(url_for('dashboard', ws_id=ws_id, ch_id=existing['channel_id']))

            # Transaction: create channel + insert two channel_members rows in one statement
            cur.execute("""
                        INSERT INTO channels (workspace_id, name, type, created_by)
                        VALUES (%s, %s, 'direct', %s) RETURNING channel_id
                        """, (ws_id, dm_name, user_id))
            new_channel_id = cur.fetchone()['channel_id']

            cur.execute("""
                        INSERT INTO channel_members (channel_id, user_id)
                        VALUES (%s, %s), (%s, %s)
                        """, (new_channel_id, user_id, new_channel_id, recipient_id))

            conn.commit()
            flash(f'Started DM with {recipient_username}.', 'success')
            return redirect(url_for('dashboard', ws_id=ws_id, ch_id=new_channel_id))
        except Exception:
            conn.rollback()
            flash('Error creating DM.', 'danger')
        finally:
            cur.close()
            conn.close()
        return redirect(url_for('dashboard', ws_id=ws_id))

    # ============ Public / Private branch (original logic) ============
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Transaction step 1: insert into channels and capture the generated channel_id via RETURNING
        cur.execute("""
                    INSERT INTO channels (workspace_id, name, type, created_by)
                    VALUES (%s, %s, %s, %s) RETURNING channel_id
                    """, (ws_id, channel_name, channel_type, user_id))
        new_channel_id = cur.fetchone()[0]

        # Transaction step 2: add the creator to channel_members
        cur.execute("""
                    INSERT INTO channel_members (channel_id, user_id)
                    VALUES (%s, %s)
                    """, (new_channel_id, user_id))

        conn.commit()
        flash(f'Channel {channel_name} created successfully!', 'success')
        return redirect(url_for('dashboard', ws_id=ws_id, ch_id=new_channel_id))
    except Exception:
        conn.rollback()
        flash('Error creating channel. Name might already exist in this workspace.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('dashboard', ws_id=ws_id))


# --- Route: profile (shows sent messages & pending invitations) ---
@app.route('/profile')
def profile():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 0. Fetch current user info (used to prefill the Edit Profile form)
    cur.execute("SELECT username, nickname FROM users WHERE user_id = %s", (user_id,))
    me = cur.fetchone()

    # 1. Fetch the user's message history
    cur.execute("""
                SELECT m.message_id, w.name AS workspace, c.name AS channel, m.posted_at, m.body
                FROM messages m
                         JOIN channels c ON c.channel_id = m.channel_id
                         JOIN workspaces w ON w.workspace_id = c.workspace_id
                WHERE m.sender_user_id = %s
                ORDER BY m.posted_at DESC
                """, (user_id,))
    my_messages = cur.fetchall()

    # 2. Fetch pending workspace invitations for this user
    cur.execute("""
                SELECT wi.workspace_id, w.name AS workspace_name, u.username AS inviter, wi.invited_at
                FROM workspace_invitations wi
                         JOIN workspaces w ON w.workspace_id = wi.workspace_id
                         JOIN users u ON u.user_id = wi.invited_by
                WHERE wi.invitee_user_id = %s
                  AND wi.status = 'pending'
                """, (user_id,))
    ws_invites = cur.fetchall()

    # 3. Fetch pending channel invitations for this user (for the private-channel invitation flow)
    cur.execute("""
                SELECT ci.channel_id, c.name AS channel_name,
                       w.name AS workspace_name, u.username AS inviter, ci.invited_at
                FROM channel_invitations ci
                         JOIN channels   c ON c.channel_id   = ci.channel_id
                         JOIN workspaces w ON w.workspace_id = c.workspace_id
                         JOIN users      u ON u.user_id      = ci.invited_by
                WHERE ci.invitee_user_id = %s
                  AND ci.status = 'pending'
                ORDER BY ci.invited_at DESC
                """, (user_id,))
    ch_invites = cur.fetchall()

    cur.close()
    conn.close()

    return render_template('profile.html',
                           me=me,
                           my_messages=my_messages,
                           ws_invites=ws_invites,
                           ch_invites=ch_invites)


# --- Route: update nickname ---
@app.route('/update_nickname', methods=['POST'])
def update_nickname():
    if 'user_id' not in session: return redirect(url_for('login'))

    user_id = session['user_id']
    new_nickname = (request.form.get('nickname') or '').strip()

    if not new_nickname:
        flash('Nickname cannot be empty.', 'danger')
        return redirect(url_for('profile'))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE users SET nickname = %s WHERE user_id = %s",
                    (new_nickname, user_id))
        conn.commit()
        flash('Nickname updated.', 'success')
    except Exception:
        conn.rollback()
        flash('Error updating nickname.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('profile'))


# --- Route: respond to a workspace invitation (accept or decline) ---
@app.route('/respond_invite', methods=['POST'])
def respond_invite():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    action = request.form.get('action')  # 'accept' or 'declined'

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Transactional: update invitation status, and (on accept) insert into members
        new_status = 'accepted' if action == 'accept' else 'declined'

        cur.execute("""
                    UPDATE workspace_invitations
                    SET status = %s
                    WHERE workspace_id = %s
                      AND invitee_user_id = %s
                    """, (new_status, ws_id, user_id))

        if action == 'accept':
            # ON CONFLICT DO NOTHING prevents duplicate-insert errors
            cur.execute("""
                        INSERT INTO workspace_members (workspace_id, user_id)
                        VALUES (%s, %s) ON CONFLICT DO NOTHING
                        """, (ws_id, user_id))

        conn.commit()
        flash(f'Invitation {new_status} successfully!', 'success')
    except Exception as e:
        conn.rollback()
        flash('Error responding to invitation.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('profile'))


# --- Route: create a workspace (also wrapped in a transaction) ---
@app.route('/create_workspace', methods=['POST'])
def create_workspace():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    name = request.form.get('name')
    description = request.form.get('description')

    if name:
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            # Transaction begin
            # 1. Insert into the workspaces table
            cur.execute("""
                        INSERT INTO workspaces (name, description, created_by)
                        VALUES (%s, %s, %s) RETURNING workspace_id
                        """, (name, description, user_id))
            new_ws_id = cur.fetchone()[0]

            # 2. Add the creator as a member and mark as admin (is_admin = TRUE)
            cur.execute("""
                        INSERT INTO workspace_members (workspace_id, user_id, is_admin)
                        VALUES (%s, %s, TRUE)
                        """, (new_ws_id, user_id))

            conn.commit()
            flash(f'Workspace "{name}" created successfully!', 'success')
            return redirect(url_for('dashboard', ws_id=new_ws_id))
        except Exception as e:
            conn.rollback()
            flash('Error: Workspace name already exists.', 'danger')
        finally:
            cur.close()
            conn.close()
    return redirect(url_for('dashboard'))


# --- Route: workspace members / admins (Project 1 Query 3) ---
@app.route('/workspace_info/<int:ws_id>')
def workspace_info(ws_id):
    if 'user_id' not in session: return redirect(url_for('login'))

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 1. Query workspace metadata
    cur.execute("SELECT * FROM workspaces WHERE workspace_id = %s", (ws_id,))
    workspace = cur.fetchone()

    # 2. Query administrators
    cur.execute("""
                SELECT u.user_id, u.username, u.email, u.nickname, wm.joined_at
                FROM workspace_members wm
                         JOIN users u ON u.user_id = wm.user_id
                WHERE wm.workspace_id = %s AND wm.is_admin = TRUE
                ORDER BY u.username
                """, (ws_id,))
    admins = cur.fetchall()

    # 3. Query regular members
    cur.execute("""
                SELECT u.user_id, u.username, u.email, u.nickname, wm.joined_at
                FROM workspace_members wm
                         JOIN users u ON u.user_id = wm.user_id
                WHERE wm.workspace_id = %s AND wm.is_admin = FALSE
                ORDER BY u.username
                """, (ws_id,))
    members = cur.fetchall()

    # 4. Whether the current user is an admin of this workspace (controls visibility of Remove buttons)
    cur.execute("""
                SELECT is_admin FROM workspace_members
                WHERE workspace_id = %s AND user_id = %s
                """, (ws_id, session['user_id']))
    row = cur.fetchone()
    is_admin = bool(row and row['is_admin'])

    cur.close()
    conn.close()
    return render_template('workspace_info.html',
                           workspace=workspace, admins=admins, members=members, is_admin=is_admin)


# --- Route: send a workspace invitation ---
@app.route('/invite_user', methods=['POST'])
def invite_user():
    if 'user_id' not in session: return redirect(url_for('login'))

    inviter_id = session['user_id']
    ws_id = request.form.get('ws_id')
    invitee_username = request.form.get('username')

    if ws_id and invitee_username:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        try:
            # 0. Authorization (P1 spec: "Administrators of a group can invite other people")
            #    Current user must be an admin of this workspace to send invitations
            cur.execute("""
                        SELECT is_admin FROM workspace_members
                        WHERE workspace_id = %s AND user_id = %s
                        """, (ws_id, inviter_id))
            row = cur.fetchone()
            if not row or not row['is_admin']:
                flash('Only workspace admins can invite people.', 'danger')
                return redirect(url_for('workspace_info', ws_id=ws_id))

            # 1. Look up the invitee
            cur.execute("SELECT user_id FROM users WHERE username = %s", (invitee_username,))
            invitee = cur.fetchone()

            if not invitee:
                flash(f'User "{invitee_username}" does not exist.', 'danger')
            else:
                invitee_id = invitee['user_id']

                # 2. Check whether the invitee is already a workspace member
                cur.execute("SELECT 1 FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
                            (ws_id, invitee_id))
                if cur.fetchone():
                    flash(f'User "{invitee_username}" is already a member of this workspace.', 'warning')
                else:
                    # 3. Insert the invitation (rely on UNIQUE constraint or catch exception if already invited)
                    cur.execute("""
                                INSERT INTO workspace_invitations (workspace_id, invitee_user_id, invited_by, status)
                                VALUES (%s, %s, %s, 'pending')
                                """, (ws_id, invitee_id, inviter_id))
                    conn.commit()
                    flash(f'Invitation sent to {invitee_username} successfully!', 'success')

        except psycopg2.IntegrityError:
            conn.rollback()
            flash(f'An invitation to "{invitee_username}" is already pending or processed.', 'warning')
        except Exception as e:
            conn.rollback()
            flash('Error sending invitation.', 'danger')
        finally:
            cur.close()
            conn.close()

    return redirect(url_for('workspace_info', ws_id=ws_id))


# --- Route: promote a workspace member to admin
@app.route('/promote_admin', methods=['POST'])
def promote_admin():
    if 'user_id' not in session: return redirect(url_for('login'))

    current_user = session['user_id']
    ws_id = request.form.get('ws_id')
    target_user = request.form.get('user_id')

    if not (ws_id and target_user):
        return redirect(url_for('dashboard'))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Check: current user must be a workspace admin
        cur.execute("""
                    SELECT is_admin FROM workspace_members
                    WHERE workspace_id = %s AND user_id = %s
                    """, (ws_id, current_user))
        row = cur.fetchone()
        if not row or not row[0]:
            flash('Only admins can promote members.', 'danger')
            return redirect(url_for('workspace_info', ws_id=ws_id))

        # Promote (restricted to is_admin = FALSE to prevent no-op)
        cur.execute("""
                    UPDATE workspace_members SET is_admin = TRUE
                    WHERE workspace_id = %s AND user_id = %s AND is_admin = FALSE
                    """, (ws_id, target_user))

        if cur.rowcount > 0:
            conn.commit()
            flash('Member promoted to admin.', 'success')
        else:
            conn.rollback()
            flash('Cannot promote: user is not a member of this workspace.', 'warning')
    except Exception:
        conn.rollback()
        flash('Error promoting member.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('workspace_info', ws_id=ws_id))


# --- Route: remove a workspace member
@app.route('/remove_member', methods=['POST'])
def remove_member():
    if 'user_id' not in session: return redirect(url_for('login'))

    current_user = session['user_id']
    ws_id = request.form.get('ws_id')
    target_user = request.form.get('user_id')

    if not (ws_id and target_user):
        return redirect(url_for('dashboard'))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # Check 1: current user must be a workspace admin
        cur.execute("""
                    SELECT is_admin FROM workspace_members
                    WHERE workspace_id = %s AND user_id = %s
                    """, (ws_id, current_user))
        row = cur.fetchone()
        if not row or not row[0]:
            flash('Only admins can remove members.', 'danger')
            return redirect(url_for('workspace_info', ws_id=ws_id))

        # Check 2: cannot remove self / cannot remove the workspace creator
        if str(target_user) == str(current_user):
            flash("You can't remove yourself.", 'warning')
            return redirect(url_for('workspace_info', ws_id=ws_id))

        cur.execute("SELECT created_by FROM workspaces WHERE workspace_id = %s", (ws_id,))
        creator = cur.fetchone()[0]
        if str(target_user) == str(creator):
            flash("Can't remove the workspace creator.", 'danger')
            return redirect(url_for('workspace_info', ws_id=ws_id))

        # Large transaction: wipe all associations the removed user has in this workspace
        # A. Delete the user's channel membership for every channel in this workspace
        cur.execute("""
                    DELETE FROM channel_members
                    WHERE user_id = %s
                      AND channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (target_user, ws_id))
        # B. Delete the user's pending channel invitations in this workspace
        cur.execute("""
                    DELETE FROM channel_invitations
                    WHERE invitee_user_id = %s
                      AND channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (target_user, ws_id))
        # C. Delete the user's workspace invitation record
        cur.execute("""
                    DELETE FROM workspace_invitations
                    WHERE workspace_id = %s AND invitee_user_id = %s
                    """, (ws_id, target_user))
        # D. Delete the user's workspace membership
        cur.execute("""
                    DELETE FROM workspace_members
                    WHERE workspace_id = %s AND user_id = %s
                    """, (ws_id, target_user))

        conn.commit()
        flash('Member removed.', 'success')
    except Exception:
        conn.rollback()
        flash('Error removing member.', 'danger')
    finally:
        cur.close()
        conn.close()

    return redirect(url_for('workspace_info', ws_id=ws_id))


# --- Route: delete a workspace (destructive; demonstrates a cascading-delete transaction) ---
@app.route('/delete_workspace/<int:ws_id>', methods=['POST'])
def delete_workspace(ws_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # 1. Authorization: only the workspace creator can delete
        cur.execute("SELECT created_by FROM workspaces WHERE workspace_id = %s", (ws_id,))
        ws = cur.fetchone()

        if not ws or ws[0] != user_id:
            flash("Permission denied: You can only delete workspaces you created.", "danger")
            return redirect(url_for('workspace_info', ws_id=ws_id))

        # 2. Transaction begin: manual cascade delete
        # Order matters: delete from the most dependent tables first, root last

        # A. Delete all messages in every channel of this workspace
        cur.execute("""
                    DELETE
                    FROM messages
                    WHERE channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (ws_id,))

        # B. Delete channel memberships for all channels in this workspace
        cur.execute("""
                    DELETE
                    FROM channel_members
                    WHERE channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (ws_id,))

        # C. Delete all channels in this workspace
        cur.execute("DELETE FROM channels WHERE workspace_id = %s", (ws_id,))

        # D. Delete all pending workspace invitations
        cur.execute("DELETE FROM workspace_invitations WHERE workspace_id = %s", (ws_id,))

        # E. Delete all workspace memberships
        cur.execute("DELETE FROM workspace_members WHERE workspace_id = %s", (ws_id,))

        # F. Finally: delete the workspace row itself
        cur.execute("DELETE FROM workspaces WHERE workspace_id = %s", (ws_id,))

        # Commit the entire transaction
        conn.commit()
        flash("Workspace deleted successfully.", "success")
        return redirect(url_for('dashboard'))

    except Exception as e:
        conn.rollback()
        # Print the error to the terminal for easier debugging
        print(f"Delete Workspace Error: {e}")
        flash("Error deleting workspace. Check server logs.", "danger")
        return redirect(url_for('workspace_info', ws_id=ws_id))
    finally:
        cur.close()
        conn.close()

if __name__ == '__main__':
    # Enable debug mode so the server auto-reloads on code changes
    app.run(debug=True, port=5000)


