/* MT Digital Store encrypted chat client.
 * P-256 ECDH + HKDF + AES-256-GCM. Private device keys and chat history
 * stay in this WebView's IndexedDB; only ciphertext reaches the relay.
 */
(() => {
  "use strict";
  const userId = Number(document.body.dataset.currentUserId || 0);
  if (!userId || !window.crypto || !crypto.subtle || !window.indexedDB) return;

  const DB_NAME = "mt-digital-store-chat-v1";
  const DB_VERSION = 2;
  const ID_STORE = "identity";
  const MSG_STORE = "messages";
  const IDENTITY_ID = "self-v2";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  // v2 gets a fresh device registration because older builds generated an
  // ECDH private key without the deriveBits usage required by this protocol.
  const deviceId = (() => {
    let id = localStorage.getItem("mt-chat-device-id-v2");
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem("mt-chat-device-id-v2", id);
    }
    return id;
  })();

  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(ID_STORE)) db.createObjectStore(ID_STORE, {keyPath:"id"});
        if (!db.objectStoreNames.contains(MSG_STORE)) {
          const store = db.createObjectStore(MSG_STORE, {keyPath:"local_id"});
          store.createIndex("conversation_id", "conversation_id", {unique:false});
          store.createIndex("message_id", "message_id", {unique:false});
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  const dbPromise = openDb();

  function tx(store, mode, action) {
    return dbPromise.then(db => new Promise((resolve, reject) => {
      const transaction = db.transaction(store, mode);
      const request = action(transaction.objectStore(store));
      transaction.oncomplete = () => resolve(request?.result);
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () => reject(transaction.error || new Error("Local chat storage failed"));
    }));
  }
  const getIdentityLocal = () => tx(ID_STORE, "readonly", s => s.get(IDENTITY_ID));
  const putIdentityLocal = value => tx(ID_STORE, "readwrite", s => s.put(value));
  const getMessage = id => tx(MSG_STORE, "readonly", s => s.get(id));
  const putMessage = value => tx(MSG_STORE, "readwrite", s => s.put(value));
  const allMessages = () => tx(MSG_STORE, "readonly", s => s.getAll());

  function b64(bytes) {
    let binary = "";
    new Uint8Array(bytes).forEach(byte => binary += String.fromCharCode(byte));
    return btoa(binary);
  }
  function fromB64(value) {
    return Uint8Array.from(atob(value), c => c.charCodeAt(0));
  }
  async function api(path, options = {}) {
    const headers = Object.assign({"Accept":"application/json", "X-CSRF-Token":csrf}, options.headers || {});
    if (options.body) headers["Content-Type"] = "application/json";
    const response = await fetch(path, Object.assign({credentials:"same-origin"}, options, {headers}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.message || data.error || ("Chat service returned " + response.status));
    return data;
  }

  let identityPromise;
  async function ensureIdentity() {
    if (identityPromise) return identityPromise;
    identityPromise = (async () => {
      let local = await getIdentityLocal();
      if (!local) {
        // deriveBits is required below to feed the shared secret into HKDF.
        const pair = await crypto.subtle.generateKey(
          {name:"ECDH", namedCurve:"P-256"}, false, ["deriveBits"]
        );
        const publicBytes = await crypto.subtle.exportKey("spki", pair.publicKey);
        local = {id:IDENTITY_ID, privateKey:pair.privateKey, publicKey:b64(publicBytes)};
        await putIdentityLocal(local);
      }
      const server = await api("/api/v2/chat/identity?device_id=" + encodeURIComponent(deviceId));
      if (!server.public_key) {
        await api("/api/v2/chat/identity", {method:"PUT", body:JSON.stringify({
          device_id:deviceId, public_key:local.publicKey
        })});
      } else if (server.public_key !== local.publicKey) {
        throw new Error("This phone's chat identity does not match the registered device key. Do not clear app data; contact support before resetting this device.");
      }
      return local;
    })().catch(error => { identityPromise = null; throw error; });
    return identityPromise;
  }

  async function sharedKey(peerPublicKey, conversationId) {
    const local = await ensureIdentity();
    const peer = await crypto.subtle.importKey(
      "spki", fromB64(peerPublicKey), {name:"ECDH", namedCurve:"P-256"}, false, []
    );
    const secret = await crypto.subtle.deriveBits(
      {name:"ECDH", public:peer}, local.privateKey, 256
    );
    const hkdfKey = await crypto.subtle.importKey("raw", secret, "HKDF", false, ["deriveKey"]);
    return crypto.subtle.deriveKey(
      {name:"HKDF", hash:"SHA-256", salt:encoder.encode("MT-DS-chat-v1"),
       info:encoder.encode(conversationId)},
      hkdfKey, {name:"AES-GCM", length:256}, false, ["encrypt", "decrypt"]
    );
  }
  async function encryptText(text, peerPublicKey, conversationId) {
    const key = await sharedKey(peerPublicKey, conversationId);
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ciphertext = await crypto.subtle.encrypt(
      {name:"AES-GCM", iv, additionalData:encoder.encode(conversationId)},
      key, encoder.encode(text)
    );
    return {iv:b64(iv), ciphertext:b64(ciphertext)};
  }
  async function decryptEnvelope(envelope) {
    await ensureIdentity();
    const key = await sharedKey(envelope.sender_public_key, envelope.conversation_id);
    const plaintext = await crypto.subtle.decrypt(
      {name:"AES-GCM", iv:fromB64(envelope.iv),
       additionalData:encoder.encode(envelope.conversation_id)},
      key, fromB64(envelope.ciphertext)
    );
    return decoder.decode(plaintext);
  }

  async function saveLocal(message) {
    const localId = message.conversation_id + ":" + message.message_id;
    if (await getMessage(localId)) return false;
    await putMessage(Object.assign({local_id:localId}, message));
    return true;
  }

  async function sendEnvelope(messageId, conversationId, kind, recipient, device, plaintext) {
    const encrypted = await encryptText(plaintext, device.public_key, conversationId);
    await api("/api/v2/chat/send", {method:"POST", body:JSON.stringify({
      message_id:messageId,
      conversation_id:conversationId,
      kind,
      recipient_id:recipient.user_id,
      recipient_device_id:device.device_id,
      sender_device_id:deviceId,
      ciphertext:encrypted.ciphertext,
      iv:encrypted.iv
    })});
  }

  async function sendDirect(peerId, body) {
    const conversationId = "direct:" + Math.min(userId, peerId) + ":" + Math.max(userId, peerId);
    const keys = await api("/api/v2/chat/keys/" + peerId);
    if (!keys.devices?.length) throw new Error("This person has not opened MT Digital Store on a device yet. Ask them to sign in once to activate encrypted messaging.");
    const peer = {user_id:peerId};
    const messageId = crypto.randomUUID();
    await saveLocal({message_id:messageId, conversation_id:conversationId,
      sender_id:userId, sender_username:"You", body, created_at:new Date().toISOString(),
      kind:"direct", mine:true});
    for (const device of keys.devices) {
      await sendEnvelope(messageId, conversationId, "direct", peer, device, body);
    }
    return conversationId;
  }

  async function sendGroup(body) {
    const conversationId = "group:MT Group";
    const result = await api("/api/v2/chat/group/members");
    const recipients = [];
    for (const member of result.members || []) {
      if (member.user_id === userId) continue;
      for (const device of member.devices || []) recipients.push({member, device});
    }
    if (!recipients.length) throw new Error("No other MT Group members have activated encrypted messaging yet.");
    const messageId = crypto.randomUUID();
    await saveLocal({message_id:messageId, conversation_id:conversationId,
      sender_id:userId, sender_username:"You", body, created_at:new Date().toISOString(),
      kind:"group", mine:true});
    for (const item of recipients) {
      await sendEnvelope(messageId, conversationId, "group",
        {user_id:item.member.user_id}, item.device, body);
    }
    return conversationId;
  }

  async function pollInbox() {
    await ensureIdentity();
    const result = await api("/api/v2/chat/inbox?device_id=" + encodeURIComponent(deviceId));
    const acknowledged = [];
    for (const envelope of result.messages || []) {
      try {
        const body = await decryptEnvelope(envelope);
        await saveLocal({
          message_id:envelope.message_id,
          conversation_id:envelope.conversation_id,
          sender_id:envelope.sender_id,
          sender_username:envelope.sender_username || "MT member",
          sender_profile_image:envelope.sender_profile_image || null,
          body,
          created_at:envelope.created_at,
          kind:envelope.kind,
          mine:false
        });
        acknowledged.push(envelope.message_id);
      } catch (error) {
        console.warn("MT encrypted message could not be decrypted; leaving it queued.", error);
      }
    }
    if (acknowledged.length) {
      await api("/api/v2/chat/ack", {method:"POST", body:JSON.stringify({
        device_id:deviceId, message_ids:acknowledged
      })});
    }
    return acknowledged.length;
  }

  async function importLegacyLocalHistory() {
    const box = document.querySelector("[data-chat-container]");
    if (!box) return;
    const conversationId = box.dataset.conversationId;
    const legacyRows = Array.from(box.querySelectorAll("[data-legacy-message]"));
    for (const row of legacyRows) {
      const body = row.querySelector("p")?.textContent || "";
      if (!body) continue;
      const senderId = Number(row.dataset.legacySenderId || 0);
      await saveLocal({
        message_id:"legacy-" + row.dataset.legacyId,
        conversation_id:conversationId,
        sender_id:senderId,
        sender_username:row.dataset.legacySenderName || (senderId === userId ? "You" : "MT member"),
        body,
        created_at:row.dataset.legacyCreatedAt || new Date().toISOString(),
        kind:conversationId.startsWith("group:") ? "group" : "direct",
        mine:row.dataset.legacyMine === "1"
      });
    }
  }

  function renderCurrent() {
    const box = document.querySelector("[data-chat-container]");
    if (!box) return;
    const conversationId = box.dataset.conversationId;
    allMessages().then(messages => {
      const selected = messages.filter(m => m.conversation_id === conversationId)
        .sort((a,b) => String(a.created_at).localeCompare(String(b.created_at)));
      box.replaceChildren();
      for (const message of selected) {
        const article = document.createElement("article");
        article.className = "chat-bubble " + (message.mine ? "mine" : "theirs");
        article.dataset.messageId = message.message_id;
        if (message.kind === "group" && !message.mine) {
          const author = document.createElement("a");
          author.className = "chat-author";
          author.href = "/u/" + encodeURIComponent(message.sender_username || "");
          const avatar = document.createElement("span");
          avatar.className = "chat-avatar";
          if (message.sender_profile_image) {
            const image = document.createElement("img");
            image.src = message.sender_profile_image;
            image.alt = "";
            avatar.append(image);
          } else {
            avatar.textContent = (message.sender_username || "M").slice(0,1).toUpperCase();
          }
          const name = document.createElement("strong");
          name.textContent = message.sender_username || "MT member";
          author.append(avatar, name);
          article.append(author);
        }
        const body = document.createElement("p");
        body.textContent = message.body;
        const time = document.createElement("small");
        time.textContent = new Date(message.created_at).toLocaleString();
        article.append(body, time);
        box.append(article);
      }
      if (!selected.length) {
        const empty = document.createElement("div");
        empty.className = "empty";
        empty.textContent = "Your encrypted conversation starts here. Messages are saved only on this phone.";
        box.append(empty);
      }
      box.scrollTop = box.scrollHeight;
    }).catch(error => console.warn("Could not render local chat history", error));
  }

  async function renderLocalConversationList() {
    const root = document.querySelector("[data-local-conversations]");
    if (!root) return;
    const messages = await allMessages();
    const latest = new Map();
    for (const message of messages) {
      const previous = latest.get(message.conversation_id);
      if (!previous || String(message.created_at) > String(previous.created_at)) {
        latest.set(message.conversation_id, message);
      }
    }
    const people = new Map();
    document.querySelectorAll('a[href^="/messages/"]').forEach(link => {
      const match = link.getAttribute("href").match(/^\/messages\/(\d+)$/);
      if (match) people.set(Number(match[1]), link.querySelector("strong")?.textContent || ("Member " + match[1]));
    });
    root.replaceChildren();
    const entries = Array.from(latest.values()).sort((a,b) =>
      String(b.created_at).localeCompare(String(a.created_at)));
    for (const message of entries) {
      const group = message.conversation_id === "group:MT Group";
      const parts = message.conversation_id.split(":");
      const peerId = group ? 0 : Number(parts[1] === String(userId) ? parts[2] : parts[1]);
      const link = document.createElement("a");
      link.className = "contact-row";
      link.href = group ? "/mt-group" : ("/messages/" + peerId);
      const avatar = document.createElement("span");
      avatar.className = "avatar";
      const title = group ? "MT Group" : (people.get(peerId) || ("Member " + peerId));
      avatar.textContent = title.slice(0,1).toUpperCase();
      const details = document.createElement("span");
      const name = document.createElement("strong");
      name.textContent = title;
      const preview = document.createElement("small");
      preview.textContent = String(message.body || "").slice(0,55);
      details.append(name, preview);
      link.append(avatar, details);
      root.append(link);
    }
  }

  async function start() {
    try {
      await ensureIdentity();
      const form = document.querySelector("[data-chat-form]");
      if (form) {
        const textarea = form.querySelector('textarea[name="body"]');
        const button = form.querySelector('button[type="submit"]');
        form.addEventListener("submit", async event => {
          event.preventDefault();
          const body = (textarea?.value || "").trim();
          if (!body || body.length > 4000) return;
          if (button) button.disabled = true;
          try {
            if (form.dataset.chatMode === "group") await sendGroup(body);
            else await sendDirect(Number(form.dataset.peerId), body);
            textarea.value = "";
            renderCurrent();
          } catch (error) {
            alert("Message not sent: " + error.message);
          } finally {
            if (button) button.disabled = false;
          }
        });
      }
      await importLegacyLocalHistory();
      await renderLocalConversationList();
      renderCurrent();
      await pollInbox();
      renderCurrent();
      window.setInterval(async () => {
        if (document.visibilityState !== "visible") return;
        try {
          await pollInbox();
          await renderLocalConversationList();
          renderCurrent();
        } catch (error) {
          console.warn("MT chat sync paused:", error);
        }
      }, 5000);
      document.addEventListener("visibilitychange", async () => {
        if (document.visibilityState === "visible") {
          try { await pollInbox(); await renderLocalConversationList(); renderCurrent(); } catch (_) {}
        }
      });
    } catch (error) {
      const status = document.querySelector("[data-chat-status]");
      if (status) status.textContent = "Encrypted messaging setup: " + error.message;
      console.warn("MT encrypted chat setup failed", error);
    }
  }

  start();
})();
