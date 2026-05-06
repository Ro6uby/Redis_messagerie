// ─────────────────────────────────────────
// STATE
// ─────────────────────────────────────────
let currentThread = null;
let currentSort = 'popular';
let currentCat = null;
let eventSource = null;
let categoryEventSource = null;

// Username is injected by Jinja2 via data-username on <body>
const currentUsername = document.body.dataset.username || '';

// ─────────────────────────────────────────
// CATEGORIES
// ─────────────────────────────────────────
async function loadCategories() {
  const res = await fetch('/api/categories');
  const cats = await res.json();

  const list = document.getElementById('cat-list');
  list.innerHTML = `<div class="cat-item" onclick="loadThreads(null)" id="cat-all">📋 Tous les fils</div>`;

  const catSelect = document.getElementById('thread-cat-select');
  catSelect.innerHTML = '<option value="">-- Choisir une catégorie --</option>';

  cats.forEach(cat => {
    const el = document.createElement('div');
    el.className = 'cat-item';
    el.id = 'cat-' + cat.id;
    el.innerHTML = `
      <span onclick="loadThreads('${cat.id}')" style="flex:1">🗂 ${cat.name}</span>
      <button class="follow-btn" id="follow-${cat.id}" onclick="followCategory('${cat.id}')">Suivre</button>
    `;
    list.appendChild(el);

    const opt = document.createElement('option');
    opt.value = cat.id;
    opt.textContent = cat.name;
    catSelect.appendChild(opt);
  });
}

async function createCategory() {
  const input = document.getElementById('new-cat-input');
  const name = input.value.trim();
  if (!name) return;
  await fetch('/api/categories', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name })
  });
  input.value = '';
  loadCategories();
}

async function followCategory(catId) {
  const res = await fetch(`/api/categories/${catId}/follow`, { method: 'POST' });
  const data = await res.json();
  const btn = document.getElementById('follow-' + catId);
  btn.textContent = data.following ? 'Suivi ✓' : 'Suivre';
  btn.classList.toggle('following', data.following);
  subscribeToCategories();
}

// ─────────────────────────────────────────
// THREADS
// ─────────────────────────────────────────
async function loadThreads(catId = null) {
  currentCat = catId;
  const params = new URLSearchParams({ sort: currentSort });
  if (catId) params.append('category_id', catId);

  const res = await fetch('/api/threads?' + params);
  const threads = await res.json();

  const list = document.getElementById('thread-list');
  list.innerHTML = '';

  if (!threads.length) {
    list.innerHTML = '<div class="empty"><div class="empty-icon">💬</div><p>Aucun fil de discussion</p></div>';
    return;
  }

  threads.forEach(t => {
    const el = document.createElement('div');
    el.className = 'thread-card';
    el.id = 'thread-' + t.id;
    el.onclick = () => openThread(t);
    const date = new Date(parseFloat(t.created_at) * 1000).toLocaleDateString('fr-FR');
    el.innerHTML = `
      <div class="thread-title">${t.title}</div>
      <div class="thread-meta">
        <span>@${t.author}</span>
        <span class="views">👁 ${t.views}</span>
        <span>💬 ${t.message_count}</span>
        <span>${date}</span>
      </div>
    `;
    list.appendChild(el);
  });
}

function setSortMode(mode, btn) {
  currentSort = mode;
  document.querySelectorAll('.sort-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  loadThreads(currentCat);
}

function toggleNewThread() {
  document.getElementById('new-thread-form').classList.toggle('hidden');
}

async function createThread() {
  const title = document.getElementById('thread-title-input').value.trim();
  const catId = document.getElementById('thread-cat-select').value;
  if (!title) return;
  if (!catId) { showNotif('Sélectionnez une catégorie', '⚠️'); return; }

  await fetch('/api/threads', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, category_id: catId })
  });
  document.getElementById('thread-title-input').value = '';
  document.getElementById('thread-cat-select').value = '';
  toggleNewThread();
  loadThreads(currentCat);
}

// ─────────────────────────────────────────
// THREAD DETAIL & MESSAGES (STREAM)
// ─────────────────────────────────────────
async function openThread(thread) {
  currentThread = thread;

  document.querySelectorAll('.thread-card').forEach(c => c.classList.remove('active'));
  const card = document.getElementById('thread-' + thread.id);
  if (card) card.classList.add('active');

  document.getElementById('thread-detail').classList.remove('hidden');
  document.getElementById('detail-title').textContent = thread.title;

  await loadMessages(thread.id);
  subscribeToThread(thread.id);
}

async function loadMessages(threadId) {
  const res = await fetch(`/api/threads/${threadId}/messages`);
  const messages = await res.json();
  renderMessages(messages);
}

function renderMessages(messages) {
  const area = document.getElementById('messages-area');
  if (!messages.length) {
    area.innerHTML = '<div class="empty"><p>Aucun message — soyez le premier !</p></div>';
    return;
  }
  area.innerHTML = '';
  messages.forEach(m => addMessageToDOM(m));
  area.scrollTop = area.scrollHeight;
}

function addMessageToDOM(m) {
  const area = document.getElementById('messages-area');
  const empty = area.querySelector('.empty');
  if (empty) empty.remove();

  const rawId = m.id || '';
  const el = document.createElement('div');
  el.className = 'message-card';
  el.id = 'msg-' + rawId.replace(/[^a-zA-Z0-9]/g, '_');
  const ts = m.timestamp ? new Date(parseFloat(m.timestamp) * 1000).toLocaleTimeString('fr-FR') : '';
  const likeCount = m.likes || 0;
  const liked = m.liked_by_me === 'True' || m.liked_by_me === true;
  el.innerHTML = `
    <div class="msg-header">
      <span class="msg-author">@${m.author}</span>
      <span class="msg-time">${ts}</span>
    </div>
    <div class="msg-content">${m.content}</div>
    <div class="msg-actions">
      <button class="like-btn ${liked ? 'liked' : ''}" onclick="likeMessage('${rawId}', this)">
        ❤️ <span class="like-count">${likeCount}</span>
      </button>
      <span class="tech-badge badge-stream">STREAM</span>
    </div>
  `;
  area.appendChild(el);
  area.scrollTop = area.scrollHeight;
}

async function sendMessage() {
  const input = document.getElementById('msg-input');
  const content = input.value.trim();
  if (!content || !currentThread) return;

  await fetch(`/api/threads/${currentThread.id}/messages`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content })
  });
  input.value = '';
  loadMessages(currentThread.id);
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('msg-input').addEventListener('keydown', e => {
    if (e.ctrlKey && e.key === 'Enter') sendMessage();
  });
});

// ─────────────────────────────────────────
// LIKES (SET Redis)
// ─────────────────────────────────────────
async function likeMessage(msgId, btn) {
  const res = await fetch(`/api/messages/${encodeURIComponent(msgId)}/like`, { method: 'POST' });
  const data = await res.json();
  btn.classList.toggle('liked', data.liked);
  btn.querySelector('.like-count').textContent = data.count;
}

// ─────────────────────────────────────────
// PUB/SUB — SSE SUBSCRIPTIONS
// ─────────────────────────────────────────
function subscribeToThread(threadId) {
  if (eventSource) eventSource.close();

  eventSource = new EventSource(`/api/subscribe/${threadId}`);
  eventSource.onmessage = (e) => {
    const data = JSON.parse(e.data);
    if (data.type === 'new_message' && data.thread_id === currentThread?.id) {
      showNotif(`@${data.author} : "${data.content.substring(0, 60)}..."`, '💬');
      loadMessages(threadId);
    }
  };
  eventSource.onerror = () => eventSource.close();
}

function subscribeToCategories() {
  if (categoryEventSource) categoryEventSource.close();

  categoryEventSource = new EventSource('/api/subscribe/categories');
  categoryEventSource.onmessage = (e) => {
    const data = JSON.parse(e.data);
    if (data.type === 'new_message' && data.thread_id !== currentThread?.id) {
      showNotif(`Nouveau message de @${data.author} dans un fil suivi`, '🔔');
    }
  };
  categoryEventSource.onerror = () => categoryEventSource.close();
}

// ─────────────────────────────────────────
// ONLINE MEMBERS (Sorted Set)
// ─────────────────────────────────────────
async function loadOnlineMembers() {
  try {
    const res = await fetch('/api/online');
    if (!res.ok) return;
    const members = await res.json();
    const list = document.getElementById('online-list');
    if (!members.length) {
      list.innerHTML = '<div class="empty"><p>Personne en ligne</p></div>';
      return;
    }
    list.innerHTML = '';
    members.forEach(m => {
      const el = document.createElement('div');
      el.className = 'member-item';
      const ago = Math.round(Date.now() / 1000 - parseFloat(m.last_active));
      el.innerHTML = `
        <div class="member-avatar">${m.username[0].toUpperCase()}</div>
        <span class="member-name">${m.username}</span>
        <span class="member-time">${ago < 60 ? ago + 's' : Math.round(ago / 60) + 'm'}</span>
      `;
      list.appendChild(el);
    });
  } catch (e) {}
}

// ─────────────────────────────────────────
// NOTIFICATIONS
// ─────────────────────────────────────────
function showNotif(msg, icon = '🔔') {
  const container = document.getElementById('notif-container');
  const el = document.createElement('div');
  el.className = 'notif';
  el.innerHTML = `<div class="notif-title">${icon} Notification <span class="tech-badge badge-pubsub">PUB/SUB</span></div>${msg}`;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

// ─────────────────────────────────────────
// INIT
// ─────────────────────────────────────────
async function init() {
  await loadCategories();
  await loadThreads(window.INITIAL_CAT || null);

  if (window.INITIAL_THREAD_ID) {
    await openThread({ id: window.INITIAL_THREAD_ID, title: window.INITIAL_THREAD_TITLE });
  }

  subscribeToCategories();
  setInterval(loadOnlineMembers, 5000);
  loadOnlineMembers();
}

init();
