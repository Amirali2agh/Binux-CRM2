(() => {
  document.documentElement.classList.add("js-ready");
  const shell = document.querySelector(".app-shell");
  const sidebar = document.querySelector(".sidebar");
  const collapse = document.querySelector(".sidebar-collapse");
  const open = document.querySelector(".mobile-menu");
  const close = document.querySelector(".sidebar-close");
  const backdrop = document.querySelector(".sidebar-backdrop");
  const workspace = document.querySelector(".workspace");
  const themeToggle = document.querySelector("[data-theme-toggle]");
  const themeState = themeToggle.querySelector("[data-theme-state]");
  const themeStorageKey = "binux-crm-theme";
  const mobile = matchMedia("(max-width: 760px)");

  function setTheme(theme, persist = false) {
    const isDark = theme === "dark";
    document.documentElement.dataset.theme = isDark ? "dark" : "light";
    themeToggle.setAttribute("aria-checked", String(isDark));
    themeState.textContent = isDark ? "روشن" : "خاموش";
    if (persist) {
      try {
        window.localStorage.setItem(themeStorageKey, isDark ? "dark" : "light");
      } catch (_) {
        // The selected theme remains active for this page if storage is unavailable.
      }
    }
  }

  setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  themeToggle.addEventListener("click", () =>
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true),
  );

  const copyFeedback = document.querySelector("[data-copy-feedback]");
  let copyFeedbackTimer;

  function copyWithSelection(value) {
    const helper = document.createElement("textarea");
    helper.value = value;
    helper.setAttribute("readonly", "");
    helper.setAttribute("aria-hidden", "true");
    helper.tabIndex = -1;
    helper.className = "copy-phone-helper";
    document.body.append(helper);
    helper.select();
    helper.setSelectionRange(0, value.length);
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (_) {
      copied = false;
    }
    helper.remove();
    return copied;
  }

  async function copyNumber(value) {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch (_) {
        // Permission or platform denial: fall through to the selection fallback.
      }
    }
    return copyWithSelection(value);
  }

  function showCopyFeedback(message) {
    if (!copyFeedback) return;
    clearTimeout(copyFeedbackTimer);
    copyFeedback.removeAttribute("hidden");
    copyFeedback.textContent = "";
    requestAnimationFrame(() => {
      copyFeedback.textContent = message;
    });
    copyFeedbackTimer = setTimeout(() => {
      copyFeedback.textContent = "";
      copyFeedback.hidden = true;
    }, 2400);
  }

  document.querySelectorAll("[data-copy-phone]").forEach((button) => {
    button.addEventListener("click", async () => {
      const number = button.dataset.copyPhone;
      if (!number) return;
      const copied = await copyNumber(number);
      button.classList.toggle("is-copied", copied);
      if (!copied) {
        showCopyFeedback("کپی نشد؛ شماره را دستی انتخاب کنید");
        return;
      }
      setTimeout(() => button.classList.remove("is-copied"), 1600);
      showCopyFeedback(`شمارهٔ ${number} کپی شد`);
    });
  });

  function setMobileOpen(value) {
    const restoreFocus = sidebar.contains(document.activeElement);
    sidebar.classList.toggle("is-mobile-open", value);
    open.setAttribute("aria-expanded", String(value));
    sidebar.inert = mobile.matches && !value;
    workspace.inert = mobile.matches && value;
    backdrop.hidden = !value;
    document.body.style.overflow = value ? "hidden" : "";
    if (value) close.focus();
    else if (mobile.matches && restoreFocus) open.focus();
    else if (!mobile.matches && restoreFocus) collapse.focus();
  }

  function setCollapsed(value) {
    shell.classList.toggle("sidebar-collapsed", value);
    collapse.setAttribute("aria-expanded", String(!value));
    collapse.setAttribute(
      "aria-label",
      value ? "بازکردن سایدبار" : "جمع‌کردن سایدبار",
    );
    collapse.title = value ? "بازکردن سایدبار" : "جمع‌کردن سایدبار";
    if (value)
      document
        .querySelectorAll(".group-toggle")
        .forEach((button) => setGroup(button, false));
  }

  function setGroup(button, expanded) {
    button.setAttribute("aria-expanded", String(expanded));
    document.getElementById(button.getAttribute("aria-controls")).hidden =
      !expanded;
  }

  document.querySelectorAll(".nav-group").forEach((group) => {
    const button = group.querySelector(".group-toggle");
    setGroup(button, group.dataset.active === "true");
    button.addEventListener("click", () => {
      if (shell.classList.contains("sidebar-collapsed")) {
        setCollapsed(false);
        setGroup(button, true);
      } else {
        setGroup(button, button.getAttribute("aria-expanded") !== "true");
      }
    });
  });

  collapse.addEventListener("click", () =>
    setCollapsed(!shell.classList.contains("sidebar-collapsed")),
  );
  open.addEventListener("click", () => setMobileOpen(true));
  close.addEventListener("click", () => setMobileOpen(false));
  backdrop.addEventListener("click", () => setMobileOpen(false));
  document.addEventListener("keydown", (event) => {
    if (!sidebar.classList.contains("is-mobile-open")) return;
    if (event.key === "Escape") {
      setMobileOpen(false);
    } else if (event.key === "Tab") {
      const focusable = [...sidebar.querySelectorAll("a[href], button")].filter(
        (element) => !element.closest("[hidden]") && element.getClientRects().length,
      );
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
  sidebar.querySelectorAll(".submenu a").forEach((link) => {
    link.addEventListener("click", () => {
      if (mobile.matches) setMobileOpen(false);
    });
  });
  mobile.addEventListener("change", () => {
    if (mobile.matches) setCollapsed(false);
    setMobileOpen(false);
  });
  setMobileOpen(false);
})();
