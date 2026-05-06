import os
import secrets
from functools import wraps
from flask import Flask, request, jsonify, session, render_template, redirect, url_for, Response
import redis_models as db

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))


# ─────────────────────────────────────────
# DECORATORS
# ─────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'error': 'Non authentifié'}), 401
            return redirect(url_for('login'))
        db.update_activity(session['user_id'])
        return f(*args, **kwargs)
    return decorated


# ─────────────────────────────────────────
# PAGES HTML
# ─────────────────────────────────────────

@app.route('/')
@login_required
def index():
    return render_template('index.html', username=session['username'])


@app.route('/categories/<cat_id>')
@login_required
def category_page(cat_id):
    cat = db.r.hgetall(f'category:{cat_id}')
    return render_template('category.html', cat_id=cat_id, cat=cat, username=session['username'])


@app.route('/threads/<thread_id>')
@login_required
def thread_page(thread_id):
    thread = db.r.hgetall(f'thread:{thread_id}')
    return render_template('thread.html', thread=thread, username=session['username'])


@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('index'))
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user_id = db.authenticate_user(username, password)
        if not user_id:
            error = 'Identifiants invalides'
        else:
            session['user_id'] = user_id
            session['username'] = username
            db.update_activity(user_id)
            return redirect(url_for('index'))
    return render_template('login.html', error=error)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('index'))
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if not username or not password:
            error = 'Tous les champs sont requis'
        else:
            user_id, err = db.register_user(username, password)
            if err:
                error = err
            else:
                session['user_id'] = user_id
                session['username'] = username
                db.update_activity(user_id)
                return redirect(url_for('index'))
    return render_template('register.html', error=error)


@app.route('/logout')
def logout():
    if 'user_id' in session:
        db.r.zrem('online:users', session['user_id'])
    session.clear()
    return redirect(url_for('login'))


# ─────────────────────────────────────────
# API — CATEGORIES
# ─────────────────────────────────────────

@app.route('/api/categories', methods=['GET'])
def get_categories():
    return jsonify(db.get_categories())


@app.route('/api/categories', methods=['POST'])
@login_required
def create_category():
    name = request.json.get('name', '').strip()
    if not name:
        return jsonify({'error': 'Nom requis'}), 400
    cat_id = db.create_category(name, session['user_id'])
    return jsonify({'id': cat_id, 'name': name})


@app.route('/api/categories/<cat_id>/follow', methods=['POST'])
@login_required
def follow_category(cat_id):
    following = db.toggle_follow_category(cat_id, session['user_id'])
    return jsonify({'following': following})


# ─────────────────────────────────────────
# API — THREADS
# ─────────────────────────────────────────

@app.route('/api/threads', methods=['GET'])
def list_threads():
    sort = request.args.get('sort', 'popular')
    cat_id = request.args.get('category_id')
    threads = db.list_threads(sort, cat_id)
    if sort == 'popular' and not cat_id:
        threads.sort(key=lambda x: float(x.get('views', 0)), reverse=True)
    return jsonify(threads)


@app.route('/api/threads', methods=['POST'])
@login_required
def create_thread():
    data = request.json
    title = data.get('title', '').strip()
    cat_id = data.get('category_id', '')
    if not title or not cat_id:
        return jsonify({'error': 'Titre et catégorie requis'}), 400
    thread_id = db.create_thread(title, cat_id, session['user_id'], session['username'])
    return jsonify({'id': thread_id, 'title': title})


# ─────────────────────────────────────────
# API — MESSAGES
# ─────────────────────────────────────────

@app.route('/api/threads/<thread_id>/messages', methods=['GET'])
@login_required
def get_messages(thread_id):
    since = request.args.get('since', '-')
    count = int(request.args.get('count', 50))
    messages = db.get_messages(thread_id, since, count, session['user_id'])
    return jsonify(messages)


@app.route('/api/threads/<thread_id>/messages', methods=['POST'])
@login_required
def post_message(thread_id):
    content = request.json.get('content', '').strip()
    if not content:
        return jsonify({'error': 'Contenu requis'}), 400
    if not db.r.exists(f'thread:{thread_id}'):
        return jsonify({'error': 'Fil introuvable'}), 404
    msg_id = db.post_message(thread_id, session['user_id'], session['username'], content)
    return jsonify({'id': msg_id, 'content': content})


# ─────────────────────────────────────────
# API — LIKES
# ─────────────────────────────────────────

@app.route('/api/messages/<msg_id>/like', methods=['POST'])
@login_required
def like_message(msg_id):
    liked, count = db.toggle_like(msg_id, session['user_id'])
    return jsonify({'liked': liked, 'count': count})


# ─────────────────────────────────────────
# API — ONLINE MEMBERS
# ─────────────────────────────────────────

@app.route('/api/online', methods=['GET'])
@login_required
def online_members():
    return jsonify(db.get_online_members())


@app.route('/api/me')
def me():
    if 'user_id' in session:
        return jsonify({'user_id': session['user_id'], 'username': session['username'], 'logged_in': True})
    return jsonify({'logged_in': False})


# ─────────────────────────────────────────
# SSE — PUB/SUB (real-time notifications)
# ─────────────────────────────────────────

@app.route('/api/subscribe/categories')
@login_required
def subscribe_categories():
    """
    SSE: subscribe to all followed category channels.
    Declared before /<thread_id> so Flask doesn't capture 'categories' as a variable.
    """
    user_id = session['user_id']

    def event_stream():
        channels = db.get_followed_category_channels(user_id)
        if not channels:
            yield ': keepalive\n\n'
            return
        pubsub = db.r.pubsub()
        pubsub.subscribe(*channels)
        try:
            for message in pubsub.listen():
                if message['type'] == 'message':
                    yield f'data: {message["data"]}\n\n'
        finally:
            pubsub.unsubscribe()
            pubsub.close()

    return Response(event_stream(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@app.route('/api/subscribe/<thread_id>')
@login_required
def subscribe_thread(thread_id):
    """SSE: subscribe to a single thread's PUB/SUB channel."""
    def event_stream():
        pubsub = db.r.pubsub()
        pubsub.subscribe(f'thread:{thread_id}')
        try:
            for message in pubsub.listen():
                if message['type'] == 'message':
                    yield f'data: {message["data"]}\n\n'
        finally:
            pubsub.unsubscribe()
            pubsub.close()

    return Response(event_stream(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000, threaded=True)
