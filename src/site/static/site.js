"use strict";
(() => {
  const $ = (id) => document.getElementById(id);

  // Light and dark. A press anywhere changes it, and the thumb can be dragged
  const theme = window.artaTheme;
  const toggle = $("theme");
  const automatic = $("automatic");
  const show = () => {
    toggle.setAttribute("aria-checked", String(theme.dark));
    automatic.setAttribute("aria-pressed", String(theme.automatic));
  };
  const turn = (dark) => {
    if (dark !== theme.dark) theme.choose(dark ? "dark" : "light");
  };
  toggle.hidden = automatic.hidden = false;
  document.addEventListener("theme", show);
  show();
  requestAnimationFrame(() => document.documentElement.classList.add("ready"));
  automatic.addEventListener("click", () => theme.choose(null));

  const travel = () => toggle.clientWidth / 2 - 3;
  let drag = null;
  let dragged = false;
  toggle.addEventListener("pointerdown", (event) => {
    dragged = false;
    drag = { x: event.clientX, from: theme.dark ? travel() : 0, last: event.clientX, at: event.timeStamp, speed: 0 };
  });
  toggle.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const moved = event.clientX - drag.x;
    if (!dragged && Math.abs(moved) < 5) return;
    if (!dragged) {
      dragged = true;
      toggle.setPointerCapture(event.pointerId);
      toggle.classList.add("dragging");
    }
    const place = Math.min(travel(), Math.max(0, drag.from + moved));
    toggle.style.setProperty("--place", `${place}px`);
    const time = event.timeStamp - drag.at;
    if (time > 0) drag.speed = (event.clientX - drag.last) / time;
    drag.last = event.clientX;
    drag.at = event.timeStamp;
    // Past 60% of the way to the other side
    const part = place / travel();
    if (theme.dark ? part < 0.4 : part > 0.6) turn(!theme.dark);
  });
  const drop = (event) => {
    if (!drag) return;
    if (dragged && event.type === "pointerup" && Math.abs(drag.speed) > 0.3) turn(drag.speed > 0);
    drag = null;
    toggle.classList.remove("dragging");
    toggle.style.removeProperty("--place");
  };
  toggle.addEventListener("pointerup", drop);
  toggle.addEventListener("pointercancel", drop);
  toggle.addEventListener("click", () => {
    if (!dragged) turn(!theme.dark);
    dragged = false;
  });

  // The list of languages closes like any menu
  const languages = document.querySelector(".languages");
  document.addEventListener("click", (event) => {
    if (!languages.contains(event.target)) languages.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !languages.open) return;
    languages.open = false;
    languages.querySelector("summary").focus();
  });

  for (const button of document.querySelectorAll(".reveal")) {
    const input = $(button.getAttribute("aria-controls"));
    button.hidden = false;
    button.addEventListener("click", () => {
      const visible = input.type === "password";
      input.type = visible ? "text" : "password";
      button.textContent = visible ? button.dataset.hide : button.dataset.show;
    });
  }

  // The token of a link comes after the "#", which never reaches a server by itself. It
  // leaves the address, and stays in this tab, so that changing the language keeps it
  const token = $("token");
  if (token) {
    const place = `arta_token:${location.pathname}`;
    const stored = (action) => {
      try {
        return action(sessionStorage);
      } catch {
        return null;
      }
    };
    const hash = new URLSearchParams(location.hash.slice(1));
    const arrived = hash.get("token");
    if (arrived) {
      stored((storage) => {
        storage.setItem(place, arrived);
        storage.setItem(`${place}:flow`, hash.get("flow") || "");
      });
      history.replaceState(null, "", location.pathname);
    }
    token.value = token.value || arrived || stored((storage) => storage.getItem(place)) || "";
    // The app that the person was logging in to
    const flow = $("flow");
    flow.value =
      flow.value || hash.get("flow") || stored((storage) => storage.getItem(`${place}:flow`)) || "";
    $("no-token").hidden = Boolean(token.value);
    token.form.querySelector("button.main").disabled = !token.value;
    token.form.addEventListener("submit", () => stored((storage) => {
      storage.removeItem(place);
      storage.removeItem(`${place}:flow`);
    }));
  }

  // How long until another email can be asked for
  for (const button of document.querySelectorAll("button[data-wait]")) {
    const label = button.textContent;
    const until = Date.now() + Number(button.dataset.wait) * 1000;
    const count = () => {
      const left = Math.ceil((until - Date.now()) / 1000);
      button.disabled = left > 0;
      button.textContent =
        left > 0
          ? `${label} (${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")})`
          : label;
      if (left <= 0) clearInterval(timer);
    };
    const timer = setInterval(count, 500);
    count();
  }

  // One press sends a form once
  for (const form of document.forms) {
    form.addEventListener("submit", (event) => {
      if (form.classList.contains("sending")) event.preventDefault();
      form.classList.add("sending");
      form.setAttribute("aria-busy", "true");
    });
  }
  // Coming back to the page with the browser's button
  addEventListener("pageshow", () => {
    for (const form of document.forms) {
      form.classList.remove("sending");
      form.removeAttribute("aria-busy");
    }
  });
})();
