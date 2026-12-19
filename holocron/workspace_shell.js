(function () {
  "use strict";

  var SIDEBAR_KEY = "holocron:sidebar-collapsed";
  var DESKTOP_QUERY = "(min-width: 861px)";

  function readCollapsed() {
    try {
      return window.localStorage.getItem(SIDEBAR_KEY) === "1";
    } catch (_err) {
      return false;
    }
  }

  function writeCollapsed(collapsed) {
    try {
      window.localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
    } catch (_err) {
      // Ignore storage restrictions.
    }
  }

  function isDesktop() {
    if (typeof window.matchMedia === "function") {
      return window.matchMedia(DESKTOP_QUERY).matches;
    }
    return window.innerWidth > 860;
  }

  function isEditable(target) {
    if (!target || !target.tagName) {
      return false;
    }
    var tag = target.tagName.toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || Boolean(target.isContentEditable);
  }

  var layout = document.getElementById("app-layout");
  var toggleBtn = document.getElementById("sidebar-toggle");
  var captureSheet = document.getElementById("capture-sheet");
  var captureFab = document.getElementById("mob-capture-fab");
  var mobileUrl = document.getElementById("mobile-capture-url");
  var dropUrl = document.getElementById("drop-url");

  function applySidebar(collapsed) {
    if (!layout) {
      return;
    }
    layout.classList.toggle("collapsed", collapsed);
    if (toggleBtn) {
      toggleBtn.textContent = collapsed ? "\u00bb" : "\u00ab";
      toggleBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      toggleBtn.setAttribute("title", collapsed ? "Expand sidebar ([)" : "Minimize sidebar ([)");
      toggleBtn.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Minimize sidebar");
    }
  }

  if (layout) {
    applySidebar(readCollapsed());
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(function () {
        layout.classList.add("shell-ready");
      });
    } else {
      layout.classList.add("shell-ready");
    }
  }

  if (toggleBtn && layout) {
    toggleBtn.addEventListener("click", function () {
      var next = !layout.classList.contains("collapsed");
      applySidebar(next);
      writeCollapsed(next);
    });
  }

  function isCaptureOpen() {
    return Boolean(captureSheet && !captureSheet.hidden);
  }

  function openCaptureSheet() {
    if (!captureSheet) {
      return;
    }
    captureSheet.hidden = false;
    document.body.classList.add("sheet-open");
    if (captureFab) {
      captureFab.setAttribute("aria-expanded", "true");
    }
    if (mobileUrl && typeof mobileUrl.focus === "function") {
      mobileUrl.focus();
    }
  }

  function closeCaptureSheet() {
    if (!captureSheet || captureSheet.hidden) {
      return;
    }
    captureSheet.hidden = true;
    document.body.classList.remove("sheet-open");
    if (captureFab) {
      captureFab.setAttribute("aria-expanded", "false");
      if (typeof captureFab.focus === "function") {
        captureFab.focus();
      }
    }
  }

  if (captureFab && captureSheet) {
    captureFab.addEventListener("click", function (event) {
      event.preventDefault();
      if (isCaptureOpen()) {
        closeCaptureSheet();
      } else {
        openCaptureSheet();
      }
    });
  }

  if (captureSheet) {
    captureSheet.addEventListener("click", function (event) {
      if (event.target === captureSheet) {
        closeCaptureSheet();
        return;
      }
      var closeTarget = event.target && typeof event.target.closest === "function"
        ? event.target.closest("[data-close-capture]")
        : null;
      if (closeTarget) {
        event.preventDefault();
        closeCaptureSheet();
      }
    });
  }

  function adjustDropHeight() {
    if (!dropUrl) {
      return;
    }
    dropUrl.style.height = "auto";
    var hasNewline = dropUrl.value.indexOf("\n") !== -1;
    var nextHeight = hasNewline ? Math.min(108, Math.max(36, dropUrl.scrollHeight)) : 32;
    dropUrl.style.height = nextHeight + "px";
  }

  if (dropUrl) {
    adjustDropHeight();
    dropUrl.addEventListener("input", adjustDropHeight);
    dropUrl.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) {
        return;
      }
      event.preventDefault();
      var form = dropUrl.form;
      if (!form) {
        return;
      }
      if (dropUrl.value.trim()) {
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
        } else {
          form.submit();
        }
      } else if (typeof form.reportValidity === "function") {
        form.reportValidity();
      }
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.isComposing) {
      return;
    }
    if (event.key === "Escape" && isCaptureOpen()) {
      event.preventDefault();
      closeCaptureSheet();
      return;
    }
    if (
      event.key === "[" &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey &&
      isDesktop() &&
      !isEditable(event.target) &&
      !isCaptureOpen() &&
      !document.body.classList.contains("reader-open") &&
      layout
    ) {
      event.preventDefault();
      var next = !layout.classList.contains("collapsed");
      applySidebar(next);
      writeCollapsed(next);
    }
  });
})();
