(function () {
  "use strict";

  var root = document.querySelector("[data-wr-reader]");
  if (!root) {
    return;
  }

  root.classList.add("wr-js");

  var flashTimer = null;

  function clearFlash() {
    document.querySelectorAll(".is-flash").forEach(function (el) {
      el.classList.remove("is-flash");
    });
    if (flashTimer !== null) {
      clearTimeout(flashTimer);
      flashTimer = null;
    }
  }

  function focusAndFlash(targetEl) {
    if (!targetEl) {
      return;
    }
    clearFlash();
    targetEl.classList.add("is-flash");
    if (!targetEl.hasAttribute("tabindex")) {
      targetEl.setAttribute("tabindex", "-1");
    }
    if (typeof targetEl.scrollIntoView === "function") {
      try {
        targetEl.scrollIntoView({ behavior: "smooth", block: "center" });
      } catch (_err) {
        targetEl.scrollIntoView();
      }
    }
    if (typeof targetEl.focus === "function") {
      try {
        targetEl.focus({ preventScroll: true });
      } catch (_err) {
        targetEl.focus();
      }
    }
    flashTimer = setTimeout(function () {
      targetEl.classList.remove("is-flash");
      flashTimer = null;
    }, 1800);
  }

  function handleSessionLoss() {
    if (typeof window.__holocronHandleSessionLoss === "function") {
      window.__holocronHandleSessionLoss();
    }
  }

  function setStatus(text, isError) {
    var statusEl = document.querySelector("[data-wr-rating-status]");
    if (!statusEl) {
      return;
    }
    statusEl.textContent = text;
    statusEl.classList.toggle("is-error", Boolean(isError));
    statusEl.hidden = !text;
  }

  function getCsrfToken(form) {
    var input = form ? form.querySelector('input[name="csrf_token"]') : null;
    if (input && input.value) {
      return input.value;
    }
    var fallback = document.querySelector('input[name="csrf_token"]');
    return fallback ? fallback.value : "";
  }

  function updateRatingUI(payload) {
    if (!payload || !payload.dimensions) {
      return;
    }
    var avgEl = document.querySelector("[data-wr-avg]");
    var avgMetaEl = document.querySelector("[data-wr-avg-meta]");
    if (payload.average === null || payload.average === undefined) {
      if (avgEl) {
        avgEl.textContent = "—";
      }
      if (avgMetaEl) {
        avgMetaEl.textContent = "No scores yet";
      }
    } else {
      var formattedAvg = Number(payload.average).toFixed(1) + " / 5";
      if (avgEl) {
        avgEl.textContent = formattedAvg;
      }
      if (avgMetaEl) {
        avgMetaEl.textContent = String(payload.available) + " of " + String(payload.total) + " dims";
      }
    }

    Object.keys(payload.dimensions).forEach(function (dim) {
      var info = payload.dimensions[dim];
      var eff = info.effective;
      var gen = info.generated;
      var state = info.source;
      var row = document.querySelector('[data-wr-rating-row="' + dim + '"]');
      if (row) {
        row.setAttribute("data-wr-source", state);
        var slider = row.querySelector('input[type="range"]');
        var sliderVal = eff !== null && eff !== undefined ? String(eff) : "3";
        if (slider) {
          slider.value = sliderVal;
          slider.defaultValue = sliderVal;
          slider.setAttribute("data-default-value", sliderVal);
        }
        var scoreEl = row.querySelector('[data-wr-score="' + dim + '"]');
        if (scoreEl) {
          scoreEl.textContent = eff !== null && eff !== undefined ? String(eff) + " / 5" : "—";
        }
        var badgeEl = row.querySelector('[data-wr-badge="' + dim + '"]');
        var hintEl = row.querySelector('[data-wr-hint="' + dim + '"]');
        var clearForm = row.querySelector('[data-rating-clear-form="' + dim + '"]');
        if (badgeEl) {
          if (state === "owner") {
            badgeEl.className = "wr-rating-badge is-owner";
            badgeEl.textContent = "Override";
          } else if (state === "generated") {
            badgeEl.className = "wr-rating-badge is-generated";
            badgeEl.textContent = "Generated";
          } else {
            badgeEl.className = "wr-rating-badge is-missing";
            badgeEl.textContent = "Missing";
          }
        }
        if (hintEl) {
          if (state === "owner") {
            hintEl.textContent = gen !== null && gen !== undefined
              ? "Generated: " + String(gen) + " / 5"
              : "Generated: Missing";
          } else if (state === "generated") {
            hintEl.textContent = "Auto · " + String(eff) + " / 5";
          } else {
            hintEl.textContent = "Unrated · drag to set";
          }
        }
        if (clearForm) {
          clearForm.hidden = state !== "owner";
        }
      }

      // Sync detailed #ratings card if present on the page
      var detailCard = document.getElementById("rating-" + dim);
      if (detailCard) {
        detailCard.classList.toggle("rating-missing", state === "missing");
        var detailValue = detailCard.querySelector(".rating-value");
        if (detailValue) {
          detailValue.textContent = eff !== null && eff !== undefined ? String(eff) + " / 5" : "Missing";
        }
        var detailSource = detailCard.querySelector(".rating-source strong");
        if (detailSource) {
          if (state === "owner") {
            var genLabel = gen !== null && gen !== undefined ? String(gen) + " / 5" : "Missing";
            detailSource.textContent = "In effect: your correction · generated value " + genLabel;
          } else if (state === "generated") {
            detailSource.textContent = "In effect: generated value";
          } else {
            detailSource.textContent = "Missing: not counted in the average";
          }
        }
        var selectEl = detailCard.querySelector('select[name="score"]');
        if (selectEl) {
          var chosen = state === "owner" && info.correction !== null && info.correction !== undefined
            ? String(info.correction)
            : "";
          selectEl.value = chosen;
          for (var i = 0; i < selectEl.options.length; i += 1) {
            selectEl.options[i].defaultSelected = selectEl.options[i].value === chosen;
          }
        }
        var submitBtn = detailCard.querySelector('.rating-form button[type="submit"]');
        if (submitBtn) {
          submitBtn.textContent = state === "owner" ? "Update correction" : "Save correction";
        }
        var detailClearForm = detailCard.querySelector('form[action$="/clear"]');
        if (detailClearForm) {
          detailClearForm.hidden = state !== "owner";
        }
      }
    });

    // Update Infobox Rating metadata row text
    var infoRows = document.querySelectorAll(".wr-info-row");
    infoRows.forEach(function (infoRow) {
      var dt = infoRow.querySelector("dt");
      var dd = infoRow.querySelector("dd");
      if (dt && dd && dt.textContent === "Rating") {
        dd.textContent = payload.average !== null && payload.average !== undefined
          ? Number(payload.average).toFixed(1) + " / 5"
          : "Unrated";
      }
    });

    // Update detailed #ratings average header text
    var detailAvg = document.querySelector("#ratings .rating-average");
    if (detailAvg) {
      while (detailAvg.firstChild) {
        detailAvg.removeChild(detailAvg.firstChild);
      }
      var strong = document.createElement("strong");
      if (payload.average === null || payload.average === undefined) {
        detailAvg.classList.add("rating-incomplete");
        strong.textContent = "Average: not available";
        detailAvg.appendChild(strong);
        detailAvg.appendChild(document.createTextNode(" · no dimension has a value yet"));
      } else {
        detailAvg.classList.remove("rating-incomplete");
        strong.textContent = "Average " + Number(payload.average).toFixed(1) + " / 5";
        detailAvg.appendChild(strong);
        detailAvg.appendChild(
          document.createTextNode(" · from " + String(payload.available) + " of " + String(payload.total) + " dimensions")
        );
        if (!payload.complete && payload.missing && payload.missing.length) {
          detailAvg.appendChild(document.createTextNode(" · "));
          var inc = document.createElement("span");
          inc.className = "rating-incomplete";
          var labels = payload.missing.map(function (key) {
            return (payload.dimensions[key] && payload.dimensions[key].label || key).toLowerCase();
          });
          inc.textContent = "Incomplete: missing " + labels.join(", ");
          detailAvg.appendChild(inc);
        }
      }
    }
  }

  function postRatingForm(form, extraFields, successMessage) {
    var action = form.getAttribute("action");
    if (!action) {
      return Promise.resolve();
    }
    var params = new URLSearchParams();
    var token = getCsrfToken(form);
    if (token) {
      params.set("csrf_token", token);
    }
    if (extraFields) {
      Object.keys(extraFields).forEach(function (k) {
        params.set(k, String(extraFields[k]));
      });
    }
    setStatus("Saving…", false);
    return fetch(action, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        Accept: "application/json",
        "X-Holocron-Live": "1",
      },
      body: params.toString(),
    })
      .then(function (resp) {
        if (resp.status === 401 || resp.status === 403 || resp.redirected) {
          handleSessionLoss();
          setStatus("Session expired or request rejected. Please sign in again.", true);
          return null;
        }
        return resp.json().then(function (data) {
          if (!resp.ok) {
            throw new Error((data && data.error) || ("HTTP " + resp.status));
          }
          return data;
        });
      })
      .then(function (data) {
        if (!data) {
          return;
        }
        updateRatingUI(data);
        setStatus(successMessage, false);
      })
      .catch(function (err) {
        setStatus("Could not save rating: " + (err && err.message ? err.message : "network error"), true);
      });
  }

  // Event delegation keeps interactions working across #84 live region patches.
  document.addEventListener("input", function (event) {
    var target = event.target;
    if (!target || !target.classList || !target.classList.contains("wr-rating-slider")) {
      return;
    }
    var form = target.form;
    if (!form) {
      return;
    }
    var dim = form.getAttribute("data-rating-slider-form");
    var scoreEl = dim ? document.querySelector('[data-wr-score="' + dim + '"]') : null;
    if (scoreEl) {
      scoreEl.textContent = String(target.value) + " / 5";
    }
  });

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (!target || !target.classList || !target.classList.contains("wr-rating-slider")) {
      return;
    }
    var form = target.form;
    if (!form) {
      return;
    }
    var dim = form.getAttribute("data-rating-slider-form");
    var labelEl = dim ? document.querySelector('label[for="wr-slider-' + dim + '"]') : null;
    var label = labelEl ? labelEl.textContent : "Rating";
    postRatingForm(form, { score: target.value }, "Saved " + label + " (" + target.value + " / 5).");
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.getAttribute) {
      return;
    }
    var sliderDim = form.getAttribute("data-rating-slider-form");
    if (sliderDim) {
      event.preventDefault();
      var slider = form.querySelector('input[type="range"]');
      if (slider) {
        postRatingForm(form, { score: slider.value }, "Saved rating (" + slider.value + " / 5).");
      }
      return;
    }
    var clearDim = form.getAttribute("data-rating-clear-form");
    if (clearDim) {
      event.preventDefault();
      var labelEl = document.querySelector('label[for="wr-slider-' + clearDim + '"]');
      var label = labelEl ? labelEl.textContent : "Rating";
      postRatingForm(form, null, "Cleared correction for " + label + ".");
    }
  });

  // Citation [N] jump and Return-to-claim navigation.
  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || typeof target.closest !== "function") {
      return;
    }

    var citeLink = target.closest("[data-cite-return]");
    if (citeLink) {
      var claimId = citeLink.getAttribute("data-cite-return");
      var href = citeLink.getAttribute("href") || "";
      if (href.charAt(0) === "#") {
        var passageEl = document.getElementById(href.slice(1));
        if (passageEl) {
          event.preventDefault();
          var returnBtn = passageEl.querySelector("[data-return-claim]");
          if (returnBtn && claimId) {
            returnBtn.setAttribute("href", "#" + claimId);
            returnBtn.setAttribute("data-return-claim", claimId);
          }
          if (typeof window.history.replaceState === "function") {
            window.history.replaceState(null, "", href);
          }
          focusAndFlash(passageEl);
        }
      }
      return;
    }

    var returnLink = target.closest("[data-return-claim]");
    if (returnLink) {
      var backId = returnLink.getAttribute("data-return-claim");
      if (backId) {
        var claimEl = document.getElementById(backId);
        if (claimEl) {
          event.preventDefault();
          if (typeof window.history.replaceState === "function") {
            window.history.replaceState(null, "", "#" + backId);
          }
          focusAndFlash(claimEl);
        }
      }
      return;
    }

    var tocLink = target.closest(".wr-toc-link");
    if (tocLink) {
      var mobDetails = tocLink.closest("details.wr-mob-toc");
      if (mobDetails) {
        mobDetails.open = false;
      }
    }
  });

  // Sticky TOC active section highlighting.
  function initTocHighlight() {
    var links = Array.prototype.slice.call(document.querySelectorAll(".wr-toc .wr-toc-link"));
    if (!links.length) {
      return;
    }
    function setActive(hash) {
      links.forEach(function (link) {
        var match = link.getAttribute("href") === hash;
        link.classList.toggle("is-active", match);
        if (match) {
          link.setAttribute("aria-current", "location");
        } else {
          link.removeAttribute("aria-current");
        }
      });
    }
    if (typeof window.IntersectionObserver !== "function") {
      setActive(links[0].getAttribute("href"));
      return;
    }
    var visible = {};
    var sections = [];
    links.forEach(function (link) {
      var href = link.getAttribute("href") || "";
      if (href.charAt(0) === "#") {
        var sec = document.getElementById(href.slice(1));
        if (sec) {
          sections.push(sec);
        }
      }
    });
    if (!sections.length) {
      return;
    }
    setActive("#" + sections[0].id);
    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          visible[entry.target.id] = entry.isIntersecting;
        });
        for (var i = 0; i < sections.length; i += 1) {
          if (visible[sections[i].id]) {
            setActive("#" + sections[i].id);
            return;
          }
        }
      },
      { rootMargin: "-72px 0px -60% 0px", threshold: [0, 0.25] }
    );
    sections.forEach(function (sec) {
      observer.observe(sec);
    });
  }

  initTocHighlight();
})();
