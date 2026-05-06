import os
import uuid
import time
import json
import hashlib
import redis

r = redis.Redis(
    host=os.environ.get('REDIS_HOST', 'localhost'),
    port=int(os.environ.get('REDIS_PORT', 6379)),
    db=0,
    decode_responses=True
)

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


# ─────────────────────────────────────────
# USERS
# ─────────────────────────────────────────

def register_user(username: str, password: str):
    """Returns (user_id, None) on success or (None, error_message) on failure."""
    if r.sismember('usernames', username):
        return None, "Nom d'utilisateur déjà pris"
    user_id = str(uuid.uuid4())
    r.hset(f'user:{user_id}', mapping={
        'id': user_id,
        'username': username,
        'password_hash': hash_password(password),
        'created_at': time.time()
    })
    r.sadd('usernames', username)
    r.set(f'username:{username}:id', user_id)
    return user_id, None


def authenticate_user(username: str, password: str):
    """Returns user_id if credentials are valid, None otherwise."""
    user_id = r.get(f'username:{username}:id')
    if not user_id:
        return None
    user = r.hgetall(f'user:{user_id}')
    if user.get('password_hash') != hash_password(password):
        return None
    return user_id


def get_user(user_id: str):
    return r.hgetall(f'user:{user_id}')


def update_activity(user_id: str):
    """Update user's last-seen timestamp in the online sorted set."""
    r.zadd('online:users', {user_id: time.time()})


# ─────────────────────────────────────────
# CATEGORIES
# ─────────────────────────────────────────

def get_categories():
    cats = []
    for cat_id in r.smembers('categories'):
        cat = r.hgetall(f'category:{cat_id}')
        if cat:
            cats.append(cat)
    return cats


def create_category(name: str, creator_id: str) -> str:
    cat_id = str(uuid.uuid4())
    r.hset(f'category:{cat_id}', mapping={
        'id': cat_id,
        'name': name,
        'created_by': creator_id
    })
    r.sadd('categories', cat_id)
    return cat_id


def toggle_follow_category(cat_id: str, user_id: str) -> bool:
    """Toggle follow. Returns True if now following, False if unfollowed."""
    key = f'category:{cat_id}:followers'
    if r.sismember(key, user_id):
        r.srem(key, user_id)
        return False
    r.sadd(key, user_id)
    return True


def get_followed_category_channels(user_id: str) -> list:
    """Return PUB/SUB channel names for all categories followed by user_id."""
    return [
        f'category:{cat_id}'
        for cat_id in r.smembers('categories')
        if r.sismember(f'category:{cat_id}:followers', user_id)
    ]


# ─────────────────────────────────────────
# THREADS
# ─────────────────────────────────────────

def create_thread(title: str, cat_id: str, author_id: str, author: str) -> str:
    thread_id = str(uuid.uuid4())
    r.hset(f'thread:{thread_id}', mapping={
        'id': thread_id,
        'title': title,
        'category_id': cat_id,
        'author_id': author_id,
        'author': author,
        'created_at': time.time(),
        'views': 0
    })
    r.sadd('threads', thread_id)
    r.zadd('threads:by_views', {thread_id: 0})
    r.zadd(f'category:{cat_id}:threads', {thread_id: time.time()})
    return thread_id


def list_threads(sort: str = 'popular', cat_id: str = None) -> list:
    if cat_id:
        thread_ids = r.zrevrange(f'category:{cat_id}:threads', 0, 49)
    elif sort == 'popular':
        thread_ids = r.zrevrange('threads:by_views', 0, 49)
    else:
        thread_ids = r.smembers('threads')

    threads = []
    for tid in thread_ids:
        t = r.hgetall(f'thread:{tid}')
        if t:
            t['message_count'] = r.xlen(f'thread:{tid}:messages')
            threads.append(t)
    return threads


# ─────────────────────────────────────────
# MESSAGES  (Redis STREAM)
# ─────────────────────────────────────────

def post_message(thread_id: str, author_id: str, author: str, content: str) -> str:
    """
    Append message to the thread Stream, increment popularity score,
    and publish a PUB/SUB notification to both the thread channel and
    the parent category channel (for category followers).
    """
    msg_id = r.xadd(f'thread:{thread_id}:messages', {
        'author_id': author_id,
        'author': author,
        'content': content,
        'timestamp': time.time()
    })
    r.hincrby(f'thread:{thread_id}', 'views', 1)
    r.zincrby('threads:by_views', 1, thread_id)

    notification = json.dumps({
        'type': 'new_message',
        'thread_id': thread_id,
        'msg_id': msg_id,
        'author': author,
        'content': content[:100],
        'timestamp': time.time()
    })
    r.publish(f'thread:{thread_id}', notification)

    thread = r.hgetall(f'thread:{thread_id}')
    cat_id = thread.get('category_id')
    if cat_id:
        r.publish(f'category:{cat_id}', notification)

    return msg_id


def get_messages(thread_id: str, since: str = '-', count: int = 50, viewer_id: str = '') -> list:
    r.hincrby(f'thread:{thread_id}', 'views', 1)
    r.zincrby('threads:by_views', 1, thread_id)

    raw = r.xrange(f'thread:{thread_id}:messages', since, '+', count=count)
    messages = []
    for msg_id, fields in raw:
        msg = dict(fields)
        msg['id'] = msg_id
        msg['likes'] = r.scard(f'msg:{msg_id}:likes')
        msg['liked_by_me'] = r.sismember(f'msg:{msg_id}:likes', viewer_id)
        messages.append(msg)
    return messages


# ─────────────────────────────────────────
# LIKES  (Redis SET)
# ─────────────────────────────────────────

def toggle_like(msg_id: str, user_id: str):
    """Returns (liked: bool, count: int)."""
    key = f'msg:{msg_id}:likes'
    if r.sadd(key, user_id) == 0:
        r.srem(key, user_id)
        return False, r.scard(key)
    return True, r.scard(key)


# ─────────────────────────────────────────
# ONLINE MEMBERS  (Redis Sorted Set)
# ─────────────────────────────────────────

def get_online_members() -> list:
    cutoff = time.time() - 300
    r.zremrangebyscore('online:users', '-inf', cutoff)
    members_raw = r.zrevrangebyscore('online:users', '+inf', cutoff, withscores=True)
    members = []
    for uid, score in members_raw:
        user = r.hgetall(f'user:{uid}')
        if user:
            members.append({
                'user_id': uid,
                'username': user.get('username'),
                'last_active': score
            })
    return members
