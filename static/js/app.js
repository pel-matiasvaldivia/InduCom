(() => {
  "use strict";

  // Menú en pantallas chicas
  document.querySelectorAll("[data-toggle]").forEach((button) => {
    const target = document.getElementById(button.dataset.toggle);
    button.addEventListener("click", () => {
      button.setAttribute("aria-expanded", String(target.classList.toggle("open")));
    });
  });

  document.addEventListener("submit", (event) => {
    const text = event.submitter?.dataset.confirm || event.target.dataset.confirm;
    if (text && !window.confirm(text)) event.preventDefault();
  });

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    const input = document.getElementById(button.dataset.copy);
    input.select();
    try { await navigator.clipboard.writeText(input.value); } catch { document.execCommand("copy"); }
    button.textContent = "Copiado";
  });

  document.querySelectorAll("[data-autosubmit]").forEach((el) => el.addEventListener("change", () => el.form.submit()));

  // Buscador con autocompletado
  function setupLookup(box) {
    const hidden = box.querySelector("input[type=hidden]");
    const input = box.querySelector("input[type=text]");
    const list = box.querySelector("ul");
    let items = [], active = -1, timer, request = 0, label = input.value;

    // Cancela búsquedas pendientes: nunca se ofrecen resultados de otro texto
    const cancel = () => { clearTimeout(timer); request++; items = []; };
    const close = () => { cancel(); list.hidden = true; active = -1; input.setAttribute("aria-expanded", "false"); };
    const highlight = () => [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === active)));
    const choose = (item) => {
      hidden.value = item.id;
      input.value = label = item.label;
      close();
      box.dispatchEvent(new CustomEvent("lookup:chosen", { bubbles: true, detail: item }));
    };
    const search = async () => {
      const turn = ++request;
      const response = await fetch(`${box.dataset.url}?q=${encodeURIComponent(input.value === label ? "" : input.value)}`);
      if (!response.ok || turn !== request) return;
      items = (await response.json()).results;
      active = -1;
      list.replaceChildren(...items.map((item) => {
        const li = document.createElement("li");
        li.setAttribute("role", "option");
        li.textContent = item.label;
        li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(item); });
        return li;
      }));
      if (!items.length) {
        const li = document.createElement("li");
        li.className = "empty";
        li.textContent = "Sin resultados";
        list.append(li);
      }
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };
    input.addEventListener("input", () => {
      hidden.value = "";
      close();
      timer = setTimeout(search, 180);
    });
    input.addEventListener("focus", search);
    input.addEventListener("blur", () => {
      close();
      if (!hidden.value) { input.value = label = ""; }
    });
    input.addEventListener("keydown", (e) => {
      if (list.hidden) return;
      if (e.key === "ArrowDown") active = Math.min(active + 1, items.length - 1);
      else if (e.key === "ArrowUp") active = Math.max(active - 1, 0);
      else if (e.key === "Enter") { e.preventDefault(); if (items[active] || items[0]) choose(items[active] || items[0]); return; }
      else if (e.key === "Escape") { close(); return; }
      else return;
      e.preventDefault();
      highlight();
    });
  }
  document.querySelectorAll(".lookup").forEach(setupLookup);

  // Al elegir un producto se completan los datos del renglón
  document.addEventListener("lookup:chosen", ({ target, detail }) => {
    const scope = target.closest(".line-row, form");
    if (!scope) return;
    for (const name of ["description", "unit_price", "vat_rate"]) {
      const field = scope.querySelector(`[name$="-${name}"]`);
      if (field && detail[name] !== undefined && detail[name] !== "") field.value = detail[name];
    }
    scope.dispatchEvent(new Event("input", { bubbles: true }));
  });

  // Renglones dinámicos (presupuestos y planes)
  const formset = document.querySelector("[data-formset]");
  if (formset) {
    const rows = formset.querySelector(".lines");
    const template = formset.querySelector("template");
    const total = formset.querySelector('[name$="-TOTAL_FORMS"]');
    const money = new Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS" });
    const cents = (n) => Math.round((n + Number.EPSILON) * 100) / 100;

    const refresh = () => {
      let net = 0, vat = 0;
      rows.querySelectorAll(".line-row:not([hidden])").forEach((row) => {
        const value = (name) => parseFloat(row.querySelector(`[name$="-${name}"]`)?.value) || 0;
        const lineNet = cents(value("quantity") * value("unit_price"));
        const lineVat = cents(lineNet * value("vat_rate") / 100);
        net += lineNet; vat += lineVat;
        const cell = row.querySelector(".line-total");
        if (cell) cell.textContent = money.format(lineNet + lineVat);
      });
      const out = formset.querySelector("[data-totals]");
      if (out) out.textContent = `Neto ${money.format(net)} · IVA ${money.format(vat)} · Total ${money.format(net + vat)}`;
    };
    formset.querySelector("[data-add]").addEventListener("click", () => {
      const holder = document.createElement("div");
      holder.innerHTML = template.innerHTML.replaceAll("__prefix__", total.value);
      const row = holder.firstElementChild;
      total.value = Number(total.value) + 1;
      rows.append(row);
      row.querySelectorAll(".lookup").forEach(setupLookup);
      row.querySelector("input:not([type=hidden]), textarea")?.focus();
      refresh();
    });
    formset.addEventListener("click", (event) => {
      const button = event.target.closest("[data-remove]");
      if (!button) return;
      const row = button.closest(".line-row");
      row.querySelector('[name$="-DELETE"]').checked = true;
      row.hidden = true;
      row.style.display = "none";
      row.querySelectorAll("[required]").forEach((el) => el.removeAttribute("required"));
      refresh();
    });
    formset.addEventListener("input", refresh);
    refresh();
  }
})();

// En pantallas chicas cada fila se muestra como ficha: cada celda lleva el título de su columna
document.querySelectorAll(".table-wrap table").forEach((table) => {
  if (!table.tHead || table.tFoot) return;
  const titles = [...table.tHead.rows[0].cells].map((c) => c.textContent.trim());
  table.classList.add("fichas");
  for (const row of table.tBodies[0].rows) [...row.cells].forEach((cell, i) => { cell.dataset.l = titles[i] || ""; });
});
