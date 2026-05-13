from flask import Flask, render_template, request, redirect, url_for, session, flash
import psycopg2
from psycopg2.extras import RealDictCursor
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
# Secret key 用于加密用户 Session，生产环境中应该使用随机复杂字符串
app.secret_key = 'super_secret_snickr_key'


# --- 数据库连接辅助函数 ---
def get_db_connection():
    conn = psycopg2.connect(
        host='localhost',
        database='snickr_db',  # 替换成你在 PostgreSQL 里建的数据库名
        user='postgres',  # 你的 pg 用户名，默认通常是 postgres
        password='yzh200331'  # 你的 pg 密码
    )
    return conn


# --- 路由：首页 (重定向到登录或工作区) ---
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


# --- 路由：注册 ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        # 获取表单提交的数据
        email = request.form['email']
        username = request.form['username']
        nickname = request.form['nickname']
        password = request.form['password']

        # 将密码加密成 hash (对应你们 schema 中的 password_hash)
        hashed_password = generate_password_hash(password)

        conn = get_db_connection()
        cur = conn.cursor()
        try:
            # 【安全注意】: 必须使用 %s 作为占位符，由 psycopg2 填入变量，绝对防止 SQL 注入！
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


# --- 路由：登录 ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        conn = get_db_connection()
        # RealDictCursor 可以让查询结果以字典形式返回，比如 user['username']，更方便
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("SELECT * FROM users WHERE username = %s", (username,))
        user = cur.fetchone()

        cur.close()
        conn.close()

        # 验证用户存在，且密码 Hash 匹配
        #if user and user['password_hash'] == password:
        if user and check_password_hash(user['password_hash'], password):
            # 将 user_id 存入 Session，代表已登录
            session['user_id'] = user['user_id']
            session['username'] = user['username']
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password', 'danger')

    return render_template('login.html')


# --- 路由：登出 ---
@app.route('/logout')
def logout():
    session.pop('user_id', None)
    session.pop('username', None)
    return redirect(url_for('login'))


# --- 路由：工作区列表 (只有登录后能看) ---
# --- 路由：核心主界面 (Dashboard) ---
@app.route('/dashboard')
def dashboard():
    # 没登录就踢回登录页
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    # 从 URL 中获取当前选中的 workspace 和 channel ID（支持书签功能！）
    ws_id = request.args.get('ws_id', type=int)
    ch_id = request.args.get('ch_id', type=int)

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 1. 查出当前用户所在的所有 Workspaces
    cur.execute("""
                SELECT w.workspace_id, w.name
                FROM workspaces w
                         JOIN workspace_members wm ON w.workspace_id = wm.workspace_id
                WHERE wm.user_id = %s
                ORDER BY w.name
                """, (user_id,))
    workspaces = cur.fetchall()

    # 如果 URL 没带 ws_id，默认选中用户的第一个 Workspace
    if not ws_id and workspaces:
        ws_id = workspaces[0]['workspace_id']

    channels = []
    if ws_id:
        # 2. 查出当前 Workspace 下，当前用户加入的 Channels
        cur.execute("""
                    SELECT c.channel_id, c.name, c.type
                    FROM channels c
                             JOIN channel_members cm ON c.channel_id = cm.channel_id
                    WHERE c.workspace_id = %s
                      AND cm.user_id = %s
                    ORDER BY c.type, c.name
                    """, (ws_id, user_id))
        channels = cur.fetchall()

    # 如果 URL 没带 ch_id，默认选中列表里的第一个 Channel
    if not ch_id and channels:
        ch_id = channels[0]['channel_id']

    messages = []
    if ch_id:
        # 3. 核心查询 (Proj 1 Query 5): 查出该频道的所有消息及发送者名字
        cur.execute("""
                    SELECT m.message_id, m.posted_at, u.username, m.body
                    FROM messages m
                             JOIN users u ON u.user_id = m.sender_user_id
                    WHERE m.channel_id = %s
                    ORDER BY m.posted_at ASC
                    """, (ch_id,))
        messages = cur.fetchall()

    cur.close()
    conn.close()

    # 将数据打包扔给网页模板
    return render_template('dashboard.html',
                           workspaces=workspaces, active_ws_id=ws_id,
                           channels=channels, active_ch_id=ch_id,
                           messages=messages)


# --- 路由：发送消息 (处理表单提交) ---
@app.route('/send_message', methods=['POST'])
def send_message():
    if 'user_id' not in session: return redirect(url_for('login'))

    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    ch_id = request.form.get('ch_id')
    body = request.form.get('body')

    if ch_id and body.strip():  # 确保内容不为空
        conn = get_db_connection()
        cur = conn.cursor()
        # 将消息插入数据库，依靠数据库默认值生成当前时间 posted_at
        cur.execute("""
                    INSERT INTO messages (channel_id, sender_user_id, body)
                    VALUES (%s, %s, %s)
                    """, (ch_id, user_id, body))
        conn.commit()
        cur.close()
        conn.close()

    # 发完消息后，网页刷新并保持在当前的频道
    return redirect(url_for('dashboard', ws_id=ws_id, ch_id=ch_id))


# --- 路由：全站搜索 (对应 Proj 1 Query 7) ---
@app.route('/search')
def search():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    # 获取网址里的 keyword 参数，比如 /search?keyword=perpendicular
    keyword = request.args.get('keyword', '')

    results = []
    if keyword:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # 核心 SQL：多表联查，且严格验证了 channel_members 和 workspace_members 权限
        search_query = """
                       SELECT m.message_id, \
                              w.name     AS workspace, \
                              c.name     AS channel,
                              u.username AS author, \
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

        # ILIKE 需要用 % 包裹关键词，代表模糊匹配
        like_keyword = f"%{keyword}%"

        # 传入三个参数：%s, %s, %s 完美防御 SQL 注入
        cur.execute(search_query, (user_id, user_id, like_keyword))
        results = cur.fetchall()

        cur.close()
        conn.close()

    # 渲染搜索结果页面
    return render_template('search.html', results=results, keyword=keyword)


# --- 新增路由：创建频道 (完美展示数据库事务 Transaction) ---
@app.route('/create_channel', methods=['POST'])
def create_channel():
    # 1. 权限验证：未登录用户直接踢回登录页
    if 'user_id' not in session:
        return redirect(url_for('login'))

    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    channel_name = request.form.get('channel_name')
    channel_type = request.form.get('channel_type')

    if ws_id and channel_name:
        conn = get_db_connection()
        cur = conn.cursor()

        # 开启容错捕获机制
        try:
            # 事务阶段 1：插入 channels 表，并使用 RETURNING 抓取自动生成的 channel_id
            cur.execute("""
                        INSERT INTO channels (workspace_id, name, type, created_by)
                        VALUES (%s, %s, %s, %s) RETURNING channel_id
                        """, (ws_id, channel_name, channel_type, user_id))

            new_channel_id = cur.fetchone()[0]

            # 事务阶段 2：将当前用户（创建者）加入 channel_members 表
            cur.execute("""
                        INSERT INTO channel_members (channel_id, user_id)
                        VALUES (%s, %s)
                        """, (new_channel_id, user_id))

            # 两步操作均未报错，正式提交写入数据库！
            conn.commit()
            flash(f'Channel {channel_name} created successfully!', 'success')

            # 成功后，带着 URL 参数重定向到刚创建的新频道
            return redirect(url_for('dashboard', ws_id=ws_id, ch_id=new_channel_id))

        except Exception as e:
            # 触发回滚：任何一步失败（比如同一工作区已有同名频道触发了 UNIQUE 约束），全部撤销
            conn.rollback()
            flash('Error creating channel. Name might already exist in this workspace.', 'danger')
        finally:
            # 释放数据库连接资源
            cur.close()
            conn.close()

    # 如果校验失败，退回到当前的工作区主页
    return redirect(url_for('dashboard', ws_id=ws_id))


# --- 路由：个人中心 (展示发送过的消息 & 待处理邀请) ---
@app.route('/profile')
def profile():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 1. 获取用户的发帖历史 (对应 Proj 1: Query 6)
    cur.execute("""
                SELECT m.message_id, w.name AS workspace, c.name AS channel, m.posted_at, m.body
                FROM messages m
                         JOIN channels c ON c.channel_id = m.channel_id
                         JOIN workspaces w ON w.workspace_id = c.workspace_id
                WHERE m.sender_user_id = %s
                ORDER BY m.posted_at DESC
                """, (user_id,))
    my_messages = cur.fetchall()

    # 2. 获取针对该用户的待处理工作区邀请
    cur.execute("""
                SELECT wi.workspace_id, w.name AS workspace_name, u.username AS inviter, wi.invited_at
                FROM workspace_invitations wi
                         JOIN workspaces w ON w.workspace_id = wi.workspace_id
                         JOIN users u ON u.user_id = wi.invited_by
                WHERE wi.invitee_user_id = %s
                  AND wi.status = 'pending'
                """, (user_id,))
    ws_invites = cur.fetchall()

    cur.close()
    conn.close()

    return render_template('profile.html', my_messages=my_messages, ws_invites=ws_invites)


# --- 路由：处理工作区邀请 (接受或拒绝) ---
@app.route('/respond_invite', methods=['POST'])
def respond_invite():
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']
    ws_id = request.form.get('ws_id')
    action = request.form.get('action')  # 'accept' 或 'declined'

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # 使用事务：更新邀请状态，并在接受时加入成员表
        new_status = 'accepted' if action == 'accept' else 'declined'

        cur.execute("""
                    UPDATE workspace_invitations
                    SET status = %s
                    WHERE workspace_id = %s
                      AND invitee_user_id = %s
                    """, (new_status, ws_id, user_id))

        if action == 'accept':
            # ON CONFLICT DO NOTHING 防止重复插入报错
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


# --- 路由：创建工作区 (同样使用事务 Transaction) ---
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
            # 事务开始
            # 1. 插入工作区表
            cur.execute("""
                        INSERT INTO workspaces (name, description, created_by)
                        VALUES (%s, %s, %s) RETURNING workspace_id
                        """, (name, description, user_id))
            new_ws_id = cur.fetchone()[0]

            # 2. 将创建者设为成员，并设为管理员 (is_admin = TRUE)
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


# --- 路由：工作区成员/管理员列表 (对应 Proj 1 Query 3) ---
@app.route('/workspace_info/<int:ws_id>')
def workspace_info(ws_id):
    if 'user_id' not in session: return redirect(url_for('login'))

    conn = get_db_connection()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # 1. 查询当前工作区信息
    cur.execute("SELECT * FROM workspaces WHERE workspace_id = %s", (ws_id,))
    workspace = cur.fetchone()

    # 2. 查询所有管理员 (Query 3 逻辑)
    cur.execute("""
                SELECT u.username, u.email, wm.joined_at
                FROM workspace_members wm
                         JOIN users u ON u.user_id = wm.user_id
                WHERE wm.workspace_id = %s
                  AND wm.is_admin = TRUE
                ORDER BY u.username
                """, (ws_id,))
    admins = cur.fetchall()

    # 3. 查询普通成员
    cur.execute("""
                SELECT u.username, u.nickname, wm.joined_at
                FROM workspace_members wm
                         JOIN users u ON u.user_id = wm.user_id
                WHERE wm.workspace_id = %s
                  AND wm.is_admin = FALSE
                """, (ws_id,))
    members = cur.fetchall()

    cur.close()
    conn.close()
    return render_template('workspace_info.html', workspace=workspace, admins=admins, members=members)


# --- 路由：发送工作区邀请 ---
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
            # 1. 查找被邀请人是否存在
            cur.execute("SELECT user_id FROM users WHERE username = %s", (invitee_username,))
            invitee = cur.fetchone()

            if not invitee:
                flash(f'User "{invitee_username}" does not exist.', 'danger')
            else:
                invitee_id = invitee['user_id']

                # 2. 检查被邀请人是不是已经在工作区里了
                cur.execute("SELECT 1 FROM workspace_members WHERE workspace_id = %s AND user_id = %s",
                            (ws_id, invitee_id))
                if cur.fetchone():
                    flash(f'User "{invitee_username}" is already a member of this workspace.', 'warning')
                else:
                    # 3. 插入邀请记录（如果已经邀请过了，利用 UNIQUE 或者直接捕获异常）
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


# --- 路由：删除工作区 (危险操作，展示级联删除事务) ---
@app.route('/delete_workspace/<int:ws_id>', methods=['POST'])
def delete_workspace(ws_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    user_id = session['user_id']

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        # 1. 权限校验：确认当前操作的用户是不是该工作区的创建者
        cur.execute("SELECT created_by FROM workspaces WHERE workspace_id = %s", (ws_id,))
        ws = cur.fetchone()

        if not ws or ws[0] != user_id:
            flash("Permission denied: You can only delete workspaces you created.", "danger")
            return redirect(url_for('workspace_info', ws_id=ws_id))

        # 2. 事务开始：手动级联删除 (Cascade Delete)
        # 顺序极其重要：必须从依赖的最底层表开始删除，最后删主表

        # A. 删除该工作区下所有频道里的消息
        cur.execute("""
                    DELETE
                    FROM messages
                    WHERE channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (ws_id,))

        # B. 删除该工作区下所有频道的成员关联
        cur.execute("""
                    DELETE
                    FROM channel_members
                    WHERE channel_id IN (SELECT channel_id FROM channels WHERE workspace_id = %s)
                    """, (ws_id,))

        # C. 删除该工作区下的所有频道
        cur.execute("DELETE FROM channels WHERE workspace_id = %s", (ws_id,))

        # D. 删除该工作区的所有待处理邀请
        cur.execute("DELETE FROM workspace_invitations WHERE workspace_id = %s", (ws_id,))

        # E. 删除该工作区的所有成员关联
        cur.execute("DELETE FROM workspace_members WHERE workspace_id = %s", (ws_id,))

        # F. 最终：删除工作区本身
        cur.execute("DELETE FROM workspaces WHERE workspace_id = %s", (ws_id,))

        # 提交整个大事务！
        conn.commit()
        flash("Workspace deleted successfully.", "success")
        return redirect(url_for('dashboard'))

    except Exception as e:
        conn.rollback()
        # 打印错误到终端方便调试
        print(f"Delete Workspace Error: {e}")
        flash("Error deleting workspace. Check server logs.", "danger")
        return redirect(url_for('workspace_info', ws_id=ws_id))
    finally:
        cur.close()
        conn.close()

if __name__ == '__main__':
    # 开启 debug 模式，每次修改代码保存后服务器会自动重启
    app.run(debug=True, port=5000)


