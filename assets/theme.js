(function () {
  const STORAGE_KEY = "sentryradar-theme";
  const VISITOR_API_URL = "https://sentryradar-visitor-counter.wdseo.workers.dev/visit";
  const VISITOR_IGNORE_KEY = "sentryradar-visitor-ignore";
  const VISITOR_SESSION_KEY = "sentryradar-visitor-counted";
  const root = document.documentElement;

  function getPreferredTheme() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === "dark" || saved === "light") return saved;
    } catch (e) {}
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      const isDark = theme === "dark";
      btn.setAttribute("aria-checked", isDark ? "true" : "false");
      btn.setAttribute("title", isDark ? "라이트 모드로 전환" : "다크 모드로 전환");
      btn.setAttribute("aria-label", isDark ? "라이트 모드로 전환" : "다크 모드로 전환");
    });
  }

  function toggleTheme() {
    const current = root.getAttribute("data-theme") === "dark" ? "dark" : "light";
    const next = current === "dark" ? "light" : "dark";
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch (e) {}
    applyTheme(next);
  }

  function initMobileMenu() {
    const btn = document.querySelector("[data-mobile-menu-toggle]");
    const drawer = document.querySelector("[data-mobile-drawer]");
    if (!btn || !drawer) return;

    function setOpen(open) {
      drawer.classList.toggle("is-open", open);
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      btn.setAttribute("aria-label", open ? "메뉴 닫기" : "메뉴 열기");
    }

    btn.addEventListener("click", function () {
      setOpen(!drawer.classList.contains("is-open"));
    });

    drawer.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () {
        setOpen(false);
      });
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth > 860 && drawer.classList.contains("is-open")) {
        setOpen(false);
      }
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && drawer.classList.contains("is-open")) {
        setOpen(false);
      }
    });
  }

  function syncVisitorTrackPreference() {
    try {
      const url = new URL(window.location.href);
      const track = url.searchParams.get("track");
      if (track === "off") {
        localStorage.setItem(VISITOR_IGNORE_KEY, "1");
      } else if (track === "on") {
        localStorage.removeItem(VISITOR_IGNORE_KEY);
      }
      if (track !== null && window.history && window.history.replaceState) {
        url.searchParams.delete("track");
        const cleanQuery = url.searchParams.toString();
        const cleanUrl = url.pathname + (cleanQuery ? "?" + cleanQuery : "") + url.hash;
        window.history.replaceState({}, document.title, cleanUrl);
      }
    } catch (e) {}
  }

  function mountVisitorBadge() {
    const footerInner = document.querySelector(".footer-inner");
    if (!footerInner) return null;
    let badge = footerInner.querySelector(".footer-visitors");
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "footer-visitors";
      badge.setAttribute("aria-label", "방문자 통계");
      badge.innerHTML =
        '<span>Today <strong data-visitor-role="today">&mdash;</strong></span>' +
        '<span aria-hidden="true">&middot;</span>' +
        '<span>Total <strong data-visitor-role="total">&mdash;</strong></span>';
      const linksEl = footerInner.querySelector(".footer-links");
      if (linksEl) {
        const sep = document.createElement("span");
        sep.className = "footer-sep";
        sep.setAttribute("aria-hidden", "true");
        sep.innerHTML = "&middot;";
        linksEl.appendChild(sep);
        linksEl.appendChild(badge);
      } else {
        footerInner.appendChild(badge);
      }
    }
    return badge;
  }

  async function initVisitorCounter() {
    syncVisitorTrackPreference();
    const badge = mountVisitorBadge();
    if (!badge || !VISITOR_API_URL) return;

    let isIgnored = false;
    let alreadyCounted = false;
    try {
      isIgnored = localStorage.getItem(VISITOR_IGNORE_KEY) === "1";
      alreadyCounted = sessionStorage.getItem(VISITOR_SESSION_KEY) === "1";
    } catch (e) {}

    const isLocalHost =
      window.location.hostname === "localhost" ||
      window.location.hostname === "127.0.0.1" ||
      window.location.protocol === "file:";

    const shouldIncrement = !isLocalHost && !isIgnored && !alreadyCounted;

    try {
      const resp = await fetch(VISITOR_API_URL, {
        method: shouldIncrement ? "POST" : "GET",
        cache: "no-store"
      });
      if (!resp.ok) return;
      const data = await resp.json();
      const todayEl = badge.querySelector('[data-visitor-role="today"]');
      const totalEl = badge.querySelector('[data-visitor-role="total"]');
      if (todayEl && Number.isFinite(data.today)) {
        todayEl.textContent = Number(data.today).toLocaleString("en-US");
      }
      if (totalEl && Number.isFinite(data.total)) {
        totalEl.textContent = Number(data.total).toLocaleString("en-US");
      }
      if (shouldIncrement) {
        try {
          sessionStorage.setItem(VISITOR_SESSION_KEY, "1");
        } catch (e) {}
      }
    } catch (e) {}
  }

  function initPageTransitions() {
    if (window.CSS && typeof window.CSS.supports === "function" && window.CSS.supports("view-transition-name: none")) {
      return;
    }
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    document.querySelectorAll(".subnav-link, .brand").forEach(function (link) {
      link.addEventListener("click", function (e) {
        if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        if (link.getAttribute("aria-current") === "page") return;
        const href = link.getAttribute("href");
        if (!href || href.startsWith("#")) return;
        e.preventDefault();
        document.body.classList.add("is-page-leaving");
        window.setTimeout(function () {
          window.location.href = link.href;
        }, 140);
      });
    });
  }

  function initSubnavScroll() {
    const wrap = document.querySelector(".header-subnav");
    const nav = wrap ? wrap.querySelector(".header-subnav-inner") : null;
    if (!wrap || !nav) return;

    let prevBtn = wrap.querySelector(".subnav-arrow--left");
    if (!prevBtn) {
      prevBtn = document.createElement("button");
      prevBtn.type = "button";
      prevBtn.className = "subnav-arrow subnav-arrow--left";
      prevBtn.setAttribute("aria-label", "메뉴 왼쪽으로 스크롤");
      prevBtn.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"></path></svg>';
      wrap.insertBefore(prevBtn, nav);
    }

    let nextBtn = wrap.querySelector(".subnav-arrow--right");
    if (!nextBtn) {
      nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "subnav-arrow subnav-arrow--right";
      nextBtn.setAttribute("aria-label", "메뉴 오른쪽으로 스크롤");
      nextBtn.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"></path></svg>';
      wrap.appendChild(nextBtn);
    }

    function updateScrollCues() {
      const maxScroll = Math.max(0, nav.scrollWidth - nav.clientWidth);
      wrap.classList.toggle("has-scroll-left", nav.scrollLeft > 4);
      wrap.classList.toggle("has-scroll-right", nav.scrollLeft < maxScroll - 4);
    }

    prevBtn.addEventListener("click", function () {
      nav.scrollBy({ left: -140, behavior: "smooth" });
    });

    nextBtn.addEventListener("click", function () {
      nav.scrollBy({ left: 140, behavior: "smooth" });
    });

    nav.addEventListener("scroll", updateScrollCues, { passive: true });
    window.addEventListener("resize", updateScrollCues);

    const activeLink = nav.querySelector('a[aria-current="page"]');
    if (activeLink && nav.scrollWidth > nav.clientWidth) {
      activeLink.scrollIntoView({ inline: "center", block: "nearest", behavior: "instant" });
    }
    updateScrollCues();

    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(updateScrollCues).catch(function () {});
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    applyTheme(getPreferredTheme());
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      btn.addEventListener("click", toggleTheme);
    });
    initMobileMenu();
    initSubnavScroll();
    initPageTransitions();
    initVisitorCounter();
  });

  if (document.readyState !== "loading") {
    applyTheme(getPreferredTheme());
  }
})();