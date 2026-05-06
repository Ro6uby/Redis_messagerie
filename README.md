# RedForum — Forum propulsé exclusivement par Redis

## Lancement

```bash
pip install -r requirements.txt
redis-server &          # lancer Redis en arrière-plan
python app.py           # lancer le serveur Flask
# → http://localhost:5000
```

---

## Architecture Redis — Explication des choix

### A. PUB/SUB vs STREAM

| | PUB/SUB | STREAM |
|---|---|---|
| **Persistance** | ❌ Non | ✅ Oui |
| **Historique** | ❌ Non | ✅ Oui (XRANGE) |
| **Offline** | ❌ Messages perdus | ✅ Reprise possible |
| **Ordre** | ✅ Oui | ✅ Oui (ID horodaté) |
| **Usage** | Notifications éphémères | Logs, messages forum |

### B. Structures Redis utilisées

```
user:{id}               → HASH    { username, password_hash, created_at }
usernames               → SET     { username1, username2 ... }
username:{name}:id      → STRING  (index inverse nom→id)

categories              → SET     { cat_id1, cat_id2 ... }
category:{id}           → HASH    { name, created_by }
category:{id}:followers → SET     { user_id1, user_id2 ... }
category:{id}:threads   → ZSET    { thread_id → timestamp }

threads                 → SET     { thread_id1, thread_id2 ... }
thread:{id}             → HASH    { title, author, views, ... }
threads:by_views        → ZSET    { thread_id → view_count }  ← popularité
thread:{id}:messages    → STREAM  { author, content, timestamp }

msg:{id}:likes          → SET     { user_id1, user_id2 ... }  ← unicité du like

online:users            → ZSET    { user_id → last_active_timestamp }
```

### C. Pourquoi les deux ?

**STREAM** pour les messages car :
- L'historique doit être consultable (`XRANGE` = lecture chronologique)
- Un utilisateur qui se connecte plus tard doit voir les anciens messages
- L'ordre est garanti par l'ID du stream (timestamp-séquence)

**PUB/SUB** pour les notifications car :
- On veut du temps réel pur (notification instantanée)
- Pas besoin de conserver la notification (éphémère)
- Implémenté via SSE (Server-Sent Events) côté client

### D. Authentification

```python
# 1. Hash du mot de passe (SHA-256)
password_hash = hashlib.sha256(password.encode()).hexdigest()

# 2. Stockage
r.hset(f'user:{user_id}', mapping={ 'password_hash': password_hash, ... })

# 3. Index inverse pour trouver l'id depuis le username
r.set(f'username:{username}:id', user_id)

# 4. Session Flask (cookie signé côté serveur)
session['user_id'] = user_id

# 5. Membres en ligne (Sorted Set, score = timestamp)
r.zadd('online:users', { user_id: time.time() })
r.expire(f'session:{user_id}', 300)  # TTL 5 min
```

### E. Flux complet — Publication d'un message

```
Client → POST /api/threads/{id}/messages
  → XADD thread:{id}:messages * author content  # STREAM (persistant)
  → HINCRBY thread:{id} views 1                 # HASH (compteur)
  → ZINCRBY threads:by_views 1 thread_id        # ZSET (popularité)
  → PUBLISH thread:{id} {notification_json}     # PUB/SUB (temps réel)
     ↓
  Tous les clients abonnés via SSE reçoivent la notification
```
