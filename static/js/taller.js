(() => {
  "use strict";
  const body = document.body, user = body.dataset.user;
  const $ = (selector, root = document) => root.querySelector(selector);
  const PAGES = "taller-paginas";

  // --- Envíos guardados en el teléfono ------------------------------------
  const db = new Promise((resolve, reject) => {
    const open = indexedDB.open("taller", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("envios", { keyPath: "id", autoIncrement: true });
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  db.catch(() => {});
  const store = async (mode, action) => {
    const tx = (await db).transaction("envios", mode);
    const request = action(tx.objectStore("envios"));
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve(request.result);
      tx.onerror = tx.onabort = () => reject(tx.error);
    });
  };
  const pending = async () => {
    try { return (await store("readonly", (s) => s.getAll())).filter((i) => i.user === user); } catch { return []; }
  };

  const cookie = (name) => document.cookie.split("; ").find((c) => c.startsWith(`${name}=`))?.split("=")[1] || "";

  // Resultado: {ok, url} | {errors} | {later: motivo}
  async function send(item) {
    const data = new FormData();
    item.fields.forEach(([name, value, filename]) => (filename ? data.append(name, value, filename) : data.append(name, value)));
    let response;
    try {
      response = await fetch(item.url, {
        method: "POST", body: data, headers: { "X-Taller": "1", "X-CSRFToken": cookie("csrftoken") },
        signal: AbortSignal.timeout(90000),
      });
    } catch { return { later: "Sin conexión" }; }
    if (response.status === 413) return { errors: ["Las fotos pesan demasiado. Mandá menos por vez."] };
    if (response.redirected || response.status === 403) return { later: "Tenés que volver a ingresar con tu usuario", session: true };
    const json = (response.headers.get("Content-Type") || "").includes("json") ? await response.json() : null;
    if (response.ok && json) return { ok: true, url: json.url, message: json.message };
    if (json?.errors) return { errors: json.errors };
    if (response.status === 404) return { errors: ["Ese registro ya no existe."] };
    return { later: "El servidor no respondió" };
  }

  let flushing = null;
  // En orden y de a uno: un avance puede depender del anterior
  const flush = () => (flushing ||= (async () => {
    let reason = "";
    for (const item of await pending()) {
      if (item.errors) continue;
      const result = await send(item);
      if (result.later) { reason = result.later; break; }
      if (result.ok) await store("readwrite", (s) => s.delete(item.id));
      else await store("readwrite", (s) => s.put({ ...item, errors: result.errors }));
    }
    await showState(reason);
    return reason;
  })().finally(() => { flushing = null; }));

  const net = $("[data-net]"), queue = $("[data-cola]");
  async function showState(reason = "") {
    const items = await pending(), failed = items.filter((i) => i.errors).length;
    const parts = [];
    if (!navigator.onLine) parts.push("Sin conexión");
    else if (reason && items.length) parts.push(reason);
    if (failed) parts.push(`${failed} con error: revisalo`);
    if (items.length - failed) parts.push(`${items.length - failed} sin enviar`);
    net.hidden = !parts.length;
    net.classList.toggle("bad", failed > 0);
    net.replaceChildren(...(parts.length ? [document.createTextNode(parts.join(" · "))] : []));
    if (items.length) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Ver";
      button.addEventListener("click", () => { listQueue(); queue.showModal(); });
      net.append(button);
    }
    if (queue.open) listQueue();
    return items;
  }

  async function listQueue() {
    const items = await pending();
    const text = (tag, content, name = "") => Object.assign(document.createElement(tag), { textContent: content, className: name });
    $("[data-lista]", queue).replaceChildren(...(items.length ? items.map((item) => {
      const box = document.createElement("div");
      box.className = "item";
      box.append(text("strong", item.title), text("p", new Date(item.created).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short", hour12: false }), "small muted"));
      (item.errors || []).forEach((e) => box.append(text("p", e, "msg error")));
      const written = item.fields.filter(([n, v, f]) => !f && ["name", "reported_issue", "diagnosis", "work_done"].includes(n) && v);
      written.forEach(([, v]) => box.append(text("p", v, "pre small")));
      const photos = item.fields.filter(([, , f]) => f).length;
      if (photos) box.append(text("p", `${photos} foto${photos > 1 ? "s" : ""}`, "small"));
      const drop = text("button", "Descartar", "link");
      drop.type = "button";
      drop.addEventListener("click", async () => {
        if (!confirm("¿Descartar este envío? Se pierde lo que cargaste.")) return;
        await store("readwrite", (s) => s.delete(item.id));
        showState();
      });
      box.append(drop);
      return box;
    }) : [text("p", "No queda nada por enviar.", "muted")]));
  }
  $("[data-reintentar]", queue).addEventListener("click", async () => {
    for (const item of await pending()) if (item.errors) await store("readwrite", (s) => s.put({ ...item, errors: null }));
    if (await flush() && !(await pending()).some((i) => i.errors)) listQueue();
  });
  document.querySelectorAll("dialog [data-cerrar]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  // --- Formularios ----------------------------------------------------------
  async function shrink(file) {
    if (!file.type.startsWith("image/")) return file;
    try {
      const image = await createImageBitmap(file, { imageOrientation: "from-image" });
      const scale = Math.min(1, 1920 / Math.max(image.width, image.height));
      if (scale === 1 && file.size < 900000 && file.type !== "image/heic") return file;
      const canvas = Object.assign(document.createElement("canvas"), {
        width: Math.round(image.width * scale), height: Math.round(image.height * scale),
      });
      canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.82));
      return blob ? new File([blob], `${file.name.replace(/\.\w+$/, "") || "foto"}.jpg`, { type: "image/jpeg" }) : file;
    } catch { return file; }
  }

  const uuid = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  };

  function say(form, lines, error) {
    $("[data-errores]", form).replaceChildren(...lines.map((line) =>
      Object.assign(document.createElement("p"), { className: `msg${error ? " error" : ""}`, textContent: line })));
    $("[data-errores]", form).scrollIntoView({ block: "center" });
  }

  document.querySelectorAll("form[data-envio]").forEach((form) => form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter || $("button.btn:not([type=button])", form);
    if (button.disabled) return;
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Enviando…";
    try {
      const fields = [["clave", uuid()]];
      for (const [name, value] of new FormData(form)) {
        if (name === "csrfmiddlewaretoken") continue;
        if (!(value instanceof File)) fields.push([name, value]);
        else if (value.size) { const file = await shrink(value); fields.push([name, file, file.name]); }
      }
      const item = { user, url: form.action, title: form.dataset.envio, fields, created: Date.now() };
      // Lo que ya estaba esperando sale primero
      const waiting = (await pending()).some((i) => !i.errors) ? await flush() : "";
      const result = waiting ? { later: waiting } : await send(item);
      if (result.ok) { location.assign(result.url); return; }
      if (result.errors) { say(form, result.errors, true); return; }
      try { await store("readwrite", (s) => s.add(item)); } catch {
        say(form, ["No hay conexión y el teléfono no pudo guardar el envío. No cierres esta pantalla y probá de nuevo."], true);
        return;
      }
      if (form.classList.contains("intake")) form.reset();
      else {
        // El próximo envío parte de lo que acaba de quedar guardado
        form.querySelectorAll("[name^=antes_]").forEach((el) => { el.value = form.elements[el.name.slice(6)].value; });
        form.querySelectorAll("input[type=file]").forEach((el) => { el.value = ""; });
      }
      form.querySelectorAll(".lookup input").forEach((el) => { el.value = ""; });
      say(form, [`${result.later}. Quedó guardado en el teléfono y se envía solo.`]);
      await showState(result.session ? result.later : "");
      if (result.session && confirm("Tu sesión venció. ¿Ingresar ahora? Lo que cargaste queda guardado.")) {
        location.assign(`/ingresar/?next=${encodeURIComponent(location.pathname)}`);
      }
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }));

  $("[data-salir]").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const count = (await pending()).length;
    if (count && !confirm(`Hay ${count} envío${count > 1 ? "s" : ""} sin mandar. Quedan en este teléfono hasta que vuelvas a ingresar. ¿Salir igual?`)) return;
    if (!navigator.onLine) { alert("Para salir hace falta conexión."); return; }
    await caches?.delete(PAGES);
    form.submit();
  });

  // --- Escáner ----------------------------------------------------------------
  const scanner = $("[data-scanner]"), video = $("video", scanner);
  let stream = null;
  const stop = () => { stream?.getTracks().forEach((t) => t.stop()); stream = null; };
  scanner.addEventListener("close", stop);

  const loadReader = () => (window.jsQR ? Promise.resolve() : new Promise((resolve, reject) => {
    document.head.append(Object.assign(document.createElement("script"), { src: body.dataset.jsqr, onload: resolve, onerror: reject }));
  }));

  async function scan(mode) {
    if (!navigator.mediaDevices?.getUserMedia) { alert("La cámara necesita que el sitio esté publicado con HTTPS. Buscá el equipo por su código."); return; }
    try {
      await loadReader();
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
    } catch { alert("No pudimos usar la cámara. Revisá el permiso o buscá el equipo por su código."); return; }
    scanner.showModal();
    video.srcObject = stream;
    await video.play();
    const canvas = document.createElement("canvas"), context = canvas.getContext("2d", { willReadFrequently: true });
    const step = async () => {
      if (!stream) return;
      const scale = Math.min(1, 720 / Math.max(video.videoWidth, 1));
      canvas.width = video.videoWidth * scale;
      canvas.height = video.videoHeight * scale;
      if (canvas.width) {
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
        const code = window.jsQR(context.getImageData(0, 0, canvas.width, canvas.height).data, canvas.width, canvas.height);
        const uid = code?.data.match(/\/e\/([0-9a-f-]{36})/i)?.[1].toLowerCase();
        if (uid) { scanner.close(); found(uid, mode); return; }
      }
      setTimeout(step, 120);
    };
    step();
  }

  async function found(uid, mode) {
    let data = null;
    try { const r = await fetch(body.dataset.datos); if (r.ok && !r.redirected) data = await r.json(); } catch { /* sin datos guardados */ }
    const id = data?.qr[uid];
    if (mode === "elegir") {
      const item = data?.equipos.find((e) => e.id === id);
      if (!item) { alert("Ese QR no corresponde a un equipo activo."); return; }
      const box = $(".known .lookup");
      $("input[type=hidden]", box).value = item.id;
      $("input[type=text]", box).value = item.label;
    } else location.assign(id ? `/taller/equipos/${id}/` : `/taller/e/${uid}/`);
  }
  document.querySelectorAll("[data-scan]").forEach((b) => b.addEventListener("click", () => scan(b.dataset.scan)));

  // --- Instalación y copia local --------------------------------------------------
  let install = null;
  const installer = $("[data-instalar]");
  window.addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); install = event; installer.hidden = false; });
  installer.addEventListener("click", () => install?.prompt());
  if (/iphone|ipad/i.test(navigator.userAgent) && !navigator.standalone) {
    installer.hidden = false;
    installer.addEventListener("click", () => alert("En Safari tocá Compartir y después «Agregar a inicio»."));
  }

  async function warm() {
    if (!$("[data-precargar]") || !navigator.onLine || Date.now() - Number(sessionStorage.precarga || 0) < 600000) return;
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller) await new Promise((done) => navigator.serviceWorker.addEventListener("controllerchange", done, { once: true }));
    sessionStorage.precarga = Date.now();
    const own = [...document.querySelectorAll(".jobs a")].slice(0, 20).map((a) => a.pathname);
    for (const url of ["/taller/", "/taller/ingreso/", "/taller/mantenimientos/", body.dataset.datos, ...own]) {
      try { await fetch(url); } catch { return; }
    }
  }

  (async () => {
    // Otro usuario en el mismo teléfono no ve las pantallas guardadas del anterior
    if (user && localStorage.taller_usuario !== user) {
      if (window.caches) await caches.delete(PAGES);
      localStorage.taller_usuario = user;
      delete sessionStorage.precarga;
    }
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register(body.dataset.sw).then(warm).catch(() => {});
      navigator.storage?.persist?.();
    }
    if ((await showState()).some((i) => !i.errors)) flush();
  })();
  window.addEventListener("online", flush);
  window.addEventListener("offline", () => showState());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) flush(); });
  setInterval(async () => { if (navigator.onLine && (await pending()).some((i) => !i.errors)) flush(); }, 30000);
})();
