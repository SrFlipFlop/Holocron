/* Reactive in-memory prototype store & simulated async background worker.
 * Each concept variant receives its own isolated store instance so switching
 * A / B / C preserves independent state until the owner clicks Reset.
 */
(function () {
  "use strict";

  const URL_RE = /https?:\/\/[^\s<>"')\]}>]+/gi;
  const FULL_URL_LINE_RE = /^https?:\/\/[^\s<>"')\]}>]+$/i;
  const TEXT_MAX_CHARS = 40000;
  const TEXT_MIN_CHARS = 20;

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(2) + " MB";
    return Math.round(bytes / 1024) + " KB";
  }

  function formatTimeNow() {
    const d = new Date();
    return d.toTimeString().slice(0, 8);
  }

  function normalizeUrl(raw) {
    let url = String(raw || "").trim().replace(/[.,;:!?)]+$/, "");
    if (!url) return "";
    try {
      const u = new URL(url);
      if (u.protocol !== "http:" && u.protocol !== "https:") return "";
      u.hash = "";
      return u.toString().replace(/\/$/, "");
    } catch (_err) {
      return "";
    }
  }

  function hostOf(rawUrl) {
    try {
      return new URL(rawUrl).hostname.replace(/^www\./, "");
    } catch (_err) {
      return "owner-supplied";
    }
  }

  function titleFromUrl(rawUrl) {
    try {
      const u = new URL(rawUrl);
      const seg = u.pathname.split("/").filter(Boolean).pop() || u.hostname;
      return seg
        .replace(/[-_]+/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase())
        .slice(0, 84);
    } catch (_err) {
      return "Captured link";
    }
  }

  function extractLinks(text) {
    const seen = new Set();
    const out = [];
    const matches = String(text || "").match(URL_RE) || [];
    for (const raw of matches) {
      const clean = normalizeUrl(raw);
      if (clean && !seen.has(clean)) {
        seen.add(clean);
        out.push(clean);
      }
    }
    return out;
  }

  /** Classify universal capture input without saving or queueing anything. */
  function analyzeCaptureInput(rawText, existingItems) {
    const text = String(rawText || "");
    const trimmed = text.trim();
    if (!trimmed) {
      return { kind: "empty", links: [], lines: [], charCount: 0 };
    }
    if (text.length > TEXT_MAX_CHARS) {
      return {
        kind: "oversize_text",
        charCount: text.length,
        maxChars: TEXT_MAX_CHARS,
        links: extractLinks(text),
        lines: [],
      };
    }

    const nonEmptyLines = trimmed.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const existingByUrl = new Map();
    for (const item of existingItems || []) {
      const norm = normalizeUrl(item.url);
      if (norm) existingByUrl.set(norm, item);
    }

    if (nonEmptyLines.length === 1 && FULL_URL_LINE_RE.test(nonEmptyLines[0])) {
      const norm = normalizeUrl(nonEmptyLines[0]);
      if (norm) {
        return {
          kind: "single_url",
          url: norm,
          duplicate: existingByUrl.get(norm) || null,
          links: [norm],
          lines: [],
          charCount: text.length,
        };
      }
    }

    // Multiple lines where at least half look like standalone URLs or URL attempts (no prose sentences)
    const looksBatch =
      nonEmptyLines.length >= 2 &&
      nonEmptyLines.every((line) => !line.includes(" ") || FULL_URL_LINE_RE.test(line));

    if (looksBatch) {
      const seenBatch = new Set();
      const lines = nonEmptyLines.map((line, idx) => {
        const norm = normalizeUrl(line);
        if (!norm) {
          return { index: idx + 1, raw: line, status: "invalid", reason: "Not a valid http(s) URL" };
        }
        if (seenBatch.has(norm)) {
          return { index: idx + 1, raw: line, url: norm, status: "duplicate", reason: "Repeated in this batch" };
        }
        seenBatch.add(norm);
        const existing = existingByUrl.get(norm);
        if (existing) {
          return {
            index: idx + 1,
            raw: line,
            url: norm,
            status: "duplicate",
            existingId: existing.id,
            existingTitle: existing.title,
            reason: `Already in library (${existing.title})`,
          };
        }
        return { index: idx + 1, raw: line, url: norm, status: "valid", reason: "Ready to queue" };
      });
      return {
        kind: "batch",
        lines,
        validCount: lines.filter((l) => l.status === "valid").length,
        duplicateCount: lines.filter((l) => l.status === "duplicate").length,
        invalidCount: lines.filter((l) => l.status === "invalid").length,
        links: lines.filter((l) => l.url).map((l) => l.url),
        charCount: text.length,
      };
    }

    const links = extractLinks(trimmed);
    if (links.length > 0) {
      return {
        kind: "social_post_with_links",
        links,
        charCount: text.length,
        tooShort: trimmed.length < TEXT_MIN_CHARS,
      };
    }

    if (trimmed.length < TEXT_MIN_CHARS) {
      return {
        kind: "too_short",
        charCount: trimmed.length,
        minChars: TEXT_MIN_CHARS,
        links: [],
        lines: [],
      };
    }

    return {
      kind: "plain_prose",
      charCount: text.length,
      links: [],
      lines: [],
    };
  }

  function createStore(variantKey) {
    let state = window.HolocronData.createInitialDataset();
    let listeners = new Set();
    let nextItemNum = 11;
    let nextAttNum = 105;
    let toastTimer = null;
    let lastToast = null;
    let scaleMode = false;
    let scaleItemsCache = null;

    function getScaleItems() {
      if (!scaleMode) return [];
      if (!scaleItemsCache && window.HolocronData.generateScaleLibraryItems) {
        scaleItemsCache = window.HolocronData.generateScaleLibraryItems(990);
      }
      return scaleItemsCache || [];
    }

    function getAllItems() {
      return scaleMode ? state.items.concat(getScaleItems()) : state.items;
    }

    function findItem(id) {
      return state.items.find((i) => i.id === id) || (scaleMode ? getScaleItems().find((i) => i.id === id) : null) || null;
    }

    function setScaleMode(enabled) {
      scaleMode = Boolean(enabled);
      notify(
        scaleMode
          ? `1,000-item scale preview enabled (${getAllItems().length.toLocaleString()} total sources indexed).`
          : `Returned to compact synthetic set (${state.items.length} sources).`,
        "kyber"
      );
      emit("scale", { scaleMode, total: getAllItems().length });
    }

    function emit(kind, detail) {
      for (const fn of listeners) {
        try {
          fn(kind, detail, state);
        } catch (err) {
          console.error(`[Holocron:${variantKey}] listener error`, err);
        }
      }
    }

    function notify(message, tone, action) {
      lastToast = { message, tone: tone || "default", action: action || null, at: Date.now() };
      emit("toast", lastToast);
      if (toastTimer) clearTimeout(toastTimer);
      toastTimer = setTimeout(() => {
        lastToast = null;
        emit("toast", null);
      }, action ? 6200 : 4200);
    }

    function counts() {
      const core = state.items;
      const all = getAllItems();
      return {
        total: all.length,
        coreTotal: core.length,
        ready: all.filter((i) => i.status === "ready").length,
        working: core.filter((i) => ["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(i.status)).length,
        analyzing: core.filter((i) => ["queued", "acquiring", "analyzing"].includes(i.status)).length,
        waiting: core.filter((i) => i.status === "waiting_for_inference").length,
        needsFix: core.filter((i) => i.status === "needs_fix").length,
        today: core.filter((i) => i.inToday && !i.dismissed && !i.readDone && i.status === "ready").length,
        archivedToday: core.filter((i) => i.inToday && (i.dismissed || i.readDone) && i.status === "ready").length,
        readToday: core.filter((i) => i.inToday && i.readDone && i.status === "ready").length,
        dismissedToday: core.filter((i) => i.inToday && i.dismissed && i.status === "ready").length,
      };
    }

    function usageSummary() {
      const atts = state.attempts;
      let measuredIn = 0, measuredOut = 0, measuredCount = 0;
      let estIn = 0, estOut = 0, estCount = 0;
      let unavailableCount = 0, localCount = 0;
      for (const a of atts) {
        if (a.usageOrigin === "provider_reported") {
          measuredCount++;
          measuredIn += a.inTok || 0;
          measuredOut += a.outTok || 0;
        } else if (a.usageOrigin === "local_estimate") {
          estCount++;
          estIn += a.inTok || 0;
          estOut += a.outTok || 0;
        } else if (a.usageOrigin === "unavailable") {
          unavailableCount++;
        } else if (a.usageOrigin === "not_applicable") {
          localCount++;
        }
      }
      return { measuredIn, measuredOut, measuredCount, estIn, estOut, estCount, unavailableCount, localCount };
    }

    function activeProviderInfo() {
      const p = window.HolocronData.PROVIDERS[state.engine.provider];
      const ps = state.engine.providerState[state.engine.provider];
      return {
        ...p,
        ...ps,
        activeModel: ps.selectedModel || p.defaultModel,
        canRunAnalysis: Boolean(ps.connected && ps.consented && state.engine.analysisEnabled),
      };
    }

    function recordAttempt(entry) {
      const att = {
        id: `att-${nextAttNum++}`,
        at: formatTimeNow(),
        ...entry,
      };
      state.attempts.unshift(att);
      if (state.attempts.length > 40) state.attempts.length = 40;
      return att;
    }

    function makeItem(fields) {
      const id = `src-${nextItemNum++}`;
      return {
        id,
        title: fields.title || "Untitled capture",
        publisher: fields.publisher || hostOf(fields.url),
        authors: fields.authors || "Pending acquisition",
        publishedAt: fields.publishedAt || "",
        observedAt: `2026-12-29 ${formatTimeNow().slice(0, 5)}`,
        url: fields.url || "",
        domain: fields.domain || "Software Engineering",
        topics: fields.topics || ["Local-First Architecture"],
        status: fields.status || "queued",
        progress: fields.progress || 8,
        stageLabel: fields.stageLabel || "Queued",
        inToday: Boolean(fields.inToday),
        readMinutes: fields.readMinutes || 4,
        coverage: fields.coverage || "none",
        coverageNote: fields.coverageNote || null,
        provenance: fields.provenance || "pending",
        depth: state.engine.depth,
        opened: false,
        readDone: false,
        dismissed: false,
        archivedReason: null,
        archivedAt: null,
        feedback: null,
        rating: null,
        discoveryContext: fields.discoveryContext || null,
        linkedItemId: fields.linkedItemId || null,
        rawSuppliedText: fields.rawSuppliedText || "",
        briefSummary: "",
        detailedSummary: "",
        takeaways: [],
        claims: [],
        passages: [],
        privateNote: fields.privateNote || "",
        oneTimeLargerLimitApproved: false,
        forceProcessNow: false,
      };
    }

    function guessTopicAndDomain(text) {
      const s = String(text || "").toLowerCase();
      if (/(security|sandbox|prompt|inject|parser|html|cve|exfil)/.test(s)) {
        return { domain: "Cybersecurity", topics: ["Agent Security Boundaries"] };
      }
      if (/(econ|capex|token|market|elastic|jevons|gdp|pricing|depreciat)/.test(s)) {
        return { domain: "Economics", topics: ["AI Economics & Capex"] };
      }
      if (/(verifier|eval|attention|model|distill|inference|llm|compute)/.test(s)) {
        return { domain: "AI Research", topics: ["Inference Scaling & Verification"] };
      }
      return { domain: "Software Engineering", topics: ["Local-First Architecture"] };
    }

    function createAndQueueUrl(rawUrl, privateNote, discoveryContext, linkedItemId) {
      const norm = normalizeUrl(rawUrl);
      if (!norm) return null;
      const existing = state.items.find((i) => normalizeUrl(i.url) === norm);
      if (existing) {
        if (discoveryContext && !existing.discoveryContext) {
          existing.discoveryContext = discoveryContext;
        }
        return { kind: "duplicate", item: existing };
      }
      const meta = guessTopicAndDomain(norm);
      const item = makeItem({
        title: titleFromUrl(norm),
        url: norm,
        publisher: hostOf(norm),
        domain: meta.domain,
        topics: meta.topics,
        privateNote: privateNote || "",
        discoveryContext: discoveryContext || null,
        linkedItemId: linkedItemId || null,
        status: "queued",
        progress: 10,
        stageLabel: "Queued for acquisition",
      });
      state.items.unshift(item);
      state.engine.admitted24h += 1;
      emit("capture", { item });
      return { kind: "created", item };
    }

    function submitSingleUrl(rawUrl, privateNote) {
      const res = createAndQueueUrl(rawUrl, privateNote);
      if (!res) {
        notify("Enter a valid public http(s) URL.", "gold");
        return { ok: false, error: "Invalid URL" };
      }
      if (res.kind === "duplicate") {
        notify(`Already in your library: "${res.item.title}". No duplicate job created.`, "kyber");
      } else {
        notify(`Saved "${res.item.title}" — queued for background acquisition.`, "ok");
      }
      emit("state", { reason: "capture_single" });
      return { ok: true, ...res };
    }

    function submitBatch(rawText, privateNote) {
      const check = analyzeCaptureInput(rawText, state.items);
      if (check.kind !== "batch") {
        return { ok: false, error: "Enter one URL per line to run a batch capture." };
      }
      const saved = [];
      const duplicates = [];
      const rejected = [];
      for (const line of check.lines) {
        if (line.status === "valid") {
          const r = createAndQueueUrl(line.url, privateNote);
          if (r && r.kind === "created") saved.push(r.item);
        } else if (line.status === "duplicate") {
          duplicates.push(line);
        } else {
          rejected.push(line);
        }
      }
      const parts = [];
      if (saved.length) parts.push(`${saved.length} queued`);
      if (duplicates.length) parts.push(`${duplicates.length} duplicate skipped`);
      if (rejected.length) parts.push(`${rejected.length} invalid kept for editing`);
      notify(parts.join(" · ") || "Nothing queued.", rejected.length ? "gold" : "ok");
      emit("state", { reason: "capture_batch" });
      return { ok: true, saved, duplicates, rejected };
    }

    function submitPastedText(opts) {
      const text = String(opts.text || "").trim();
      if (text.length < TEXT_MIN_CHARS) {
        notify(`Supply at least ${TEXT_MIN_CHARS} characters of source text.`, "gold");
        return { ok: false, error: "Text too short" };
      }
      if (text.length > TEXT_MAX_CHARS) {
        notify(`Text exceeds ${TEXT_MAX_CHARS.toLocaleString()} characters. Nothing was clipped or saved.`, "gold");
        return { ok: false, error: "Text too long" };
      }
      if (!opts.coverage) {
        notify("Choose coverage (full, excerpt, or abstract-only) before saving.", "gold");
        return { ok: false, error: "Coverage required" };
      }
      const meta = guessTopicAndDomain(text + " " + (opts.title || ""));
      const prov = opts.provenance || "owner-supplied";
      const item = makeItem({
        title: (opts.title || "").trim() || text.slice(0, 62).replace(/\s+\S*$/, "") + "…",
        publisher: (opts.attribution || "").trim() || (prov === "owner-supplied-post" ? "Owner-supplied social post" : "Owner-supplied text"),
        authors: (opts.attribution || "").trim() || "Owner-supplied author",
        url: normalizeUrl(opts.referenceUrl || ""),
        domain: meta.domain,
        topics: meta.topics,
        coverage: opts.coverage,
        coverageNote: opts.coverage === "excerpt" ? "Excerpt only — supplied text covers selected passages." : opts.coverage === "abstract-only" ? "Abstract-only text supplied by owner." : null,
        provenance: prov,
        rawSuppliedText: text,
        privateNote: opts.privateNote || "",
        discoveryContext: opts.discoveryContext || null,
        linkedItemId: opts.linkedItemId || null,
        status: state.engine.analysisEnabled && activeProviderInfo().connected && activeProviderInfo().consented ? "analyzing" : "waiting_for_inference",
        progress: 28,
        stageLabel: state.engine.analysisEnabled ? "Analyzing supplied text" : "Saved · Waiting for analysis to resume",
      });
      state.items.unshift(item);
      state.engine.admitted24h += 1;
      notify(`Retained "${item.title}" (${item.coverage}). Private note kept local.`, "ok");
      emit("capture", { item });
      emit("state", { reason: "capture_text" });
      return { ok: true, item };
    }

    function submitSocialPost(opts) {
      const text = String(opts.text || "").trim();
      const scope = opts.scope; // 'article' | 'post' | 'both'
      const dest = normalizeUrl(opts.destinationUrl || "");
      const postAuthor = (opts.attribution || "").trim() || "Social post author";
      const permalink = normalizeUrl(opts.permalink || "");
      const discoveryContext = {
        platform: permalink.includes("linkedin") || /linkedin/i.test(text) ? "LinkedIn" : "X / Social",
        author: postAuthor,
        permalink: permalink || "",
        commentary: text,
        attributionNote: "Social post commentary retained separately from underlying article claims.",
      };

      if (scope === "article") {
        if (!dest) {
          notify("Choose a linked article URL first.", "gold");
          return { ok: false, error: "Destination URL required" };
        }
        const r = createAndQueueUrl(dest, opts.privateNote, discoveryContext);
        if (!r) return { ok: false, error: "Invalid destination URL" };
        notify(
          r.kind === "duplicate"
            ? `Linked discovery context to existing "${r.item.title}".`
            : `Saved article with post retained as discovery context only.`,
          "ok"
        );
        emit("state", { reason: "capture_social_article" });
        return { ok: true, created: [r.item], scope };
      }

      if (scope === "post") {
        const res = submitPastedText({
          text,
          title: opts.title || `Post by ${postAuthor}`,
          attribution: postAuthor,
          referenceUrl: permalink,
          coverage: opts.coverage || "full",
          privateNote: opts.privateNote,
          provenance: "owner-supplied-post",
        });
        if (!res.ok) return res;
        return { ok: true, created: [res.item], scope };
      }

      if (scope === "both") {
        if (!dest) {
          notify("Choose a linked article URL when saving both.", "gold");
          return { ok: false, error: "Destination URL required" };
        }
        const postRes = submitPastedText({
          text,
          title: opts.title || `Post by ${postAuthor}`,
          attribution: postAuthor,
          referenceUrl: permalink,
          coverage: opts.coverage || "full",
          privateNote: opts.privateNote,
          provenance: "owner-supplied-post",
        });
        if (!postRes.ok) return postRes;
        const artRes = createAndQueueUrl(dest, "", discoveryContext, postRes.item.id);
        if (artRes && artRes.item) {
          postRes.item.linkedItemId = artRes.item.id;
        }
        notify(`Saved post and linked article as two separate source items with distinct provenance.`, "ok");
        emit("state", { reason: "capture_social_both" });
        return { ok: true, created: [postRes.item, artRes ? artRes.item : null].filter(Boolean), scope };
      }

      return { ok: false, error: "Choose article, post, or both." };
    }

    function retryOversizeOnce(itemId) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item || item.blockerKind !== "oversize_html") return;
      if (item.status !== "needs_fix") return;
      item.oneTimeLargerLimitApproved = true;
      item.status = "queued";
      item.progress = 12;
      item.stageLabel = "Queued · 4 MB one-time download approved";
      item.forceProcessNow = false;
      recordAttempt({
        itemId: item.id,
        itemTitle: item.title,
        stage: "acquire",
        provider: "local",
        model: "—",
        status: "running",
        usageOrigin: "not_applicable",
        inTok: null,
        outTok: null,
        note: "One-time 4 MB download override approved (global default remains 512 KB)",
      });
      notify(`Approved one-time 4 MB download for "${item.title}". Global default stays 512 KB.`, "kyber");
      emit("state", { reason: "retry_oversize", itemId });
    }

    function unblockWithInput(itemId, rawInput, privateNote) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return { ok: false };
      const text = String(rawInput || "").trim();
      if (!text) {
        notify("Paste a direct article URL or the source text to unblock.", "gold");
        return { ok: false };
      }
      if (privateNote !== undefined) {
        item.privateNote = privateNote;
      }
      const norm = normalizeUrl(text);
      if (norm && !text.includes("\n") && !text.includes(" ")) {
        item.url = norm;
        item.publisher = hostOf(norm);
        item.blockerKind = null;
        item.status = "queued";
        item.progress = 15;
        item.stageLabel = "Queued · Unblocked with direct URL";
        notify(`Unblocked "${item.title}" using direct link.`, "ok");
      } else {
        item.rawSuppliedText = text;
        item.provenance = "owner-supplied-post";
        item.coverage = text.length > 600 ? "full" : "excerpt";
        item.blockerKind = null;
        item.status = state.engine.analysisEnabled ? "analyzing" : "waiting_for_inference";
        item.progress = 34;
        item.stageLabel = state.engine.analysisEnabled ? "Analyzing supplied post text" : "Retained · Waiting for analysis";
        notify(`Unblocked "${item.title}" with pasted text (${item.coverage}).`, "ok");
      }
      emit("state", { reason: "unblock", itemId });
      return { ok: true };
    }

    function processNow(itemId) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      const pInfo = activeProviderInfo();
      if (!pInfo.connected || !pInfo.consented) {
        notify(`Connect and confirm consent for ${pInfo.shortLabel} in Engine first.`, "gold");
        return;
      }
      if (item.status === "waiting_for_inference" || item.status === "queued") {
        item.status = "analyzing";
        item.progress = Math.max(item.progress || 0, 35);
        item.stageLabel = "Analyzing (manual run)";
        item.forceProcessNow = true;
        notify(`Running "${item.title}" now on ${pInfo.shortLabel} (${pInfo.activeModel}).`, "kyber");
        emit("state", { reason: "process_now", itemId });
      }
    }

    function completeAnalysis(item) {
      const payload = window.HolocronData.createCompletedPayload(item);
      Object.assign(item, payload);
      item.status = "ready";
      item.progress = 100;
      item.stageLabel = "Ready";
      item.depth = state.engine.depth;
      item.forceProcessNow = false;

      const pInfo = activeProviderInfo();
      if (pInfo.id === "chatgpt") {
        recordAttempt({
          itemId: item.id,
          itemTitle: item.title,
          stage: "analyze",
          provider: "chatgpt",
          model: pInfo.activeModel,
          status: "completed",
          usageOrigin: "provider_reported",
          inTok: 2100 + Math.floor(item.title.length * 42),
          outTok: 680 + Math.floor(item.passages.length * 95),
          note: "Measured by ChatGPT",
        });
      } else {
        recordAttempt({
          itemId: item.id,
          itemTitle: item.title,
          stage: "analyze",
          provider: "antigravity",
          model: pInfo.activeModel,
          status: "completed",
          usageOrigin: "local_estimate",
          inTok: 2600 + Math.floor(item.title.length * 38),
          outTok: 790 + Math.floor(item.passages.length * 90),
          note: "Local estimate (CLI unmeasured)",
        });
      }
      // Update any existing running attempt for this item
      for (const a of state.attempts) {
        if (a.itemId === item.id && a.status === "running") {
          a.status = "completed";
          a.note = a.stage === "acquire" ? "Downloaded successfully (one-time 4 MB limit)" : "Completed";
        }
      }
      notify(`Ready to read: "${item.title}"`, "ok");
    }

    function tick() {
      let changed = false;
      const transitions = [];
      const pInfo = activeProviderInfo();

      for (const item of state.items) {
        const prevStatus = item.status;
        if (item.status === "queued") {
          item.status = "acquiring";
          item.progress = 26;
          item.stageLabel = item.oneTimeLargerLimitApproved
            ? "Acquiring with one-time 4 MB limit…"
            : "Acquiring readable content…";
          changed = true;
        } else if (item.status === "acquiring") {
          // Simulate known blockers for sample URLs
          if (!item.oneTimeLargerLimitApproved && /oversize/i.test(item.url)) {
            item.status = "needs_fix";
            item.blockerKind = "oversize_html";
            item.blockerBytes = 1364000;
            item.defaultLimitBytes = 512000;
            item.proposedLimitBytes = 4194304;
            item.blockerHeadline = "HTML download exceeded the 512 KB default limit (1.30 MB received)";
            item.blockerDetail = "Inline markup pushed this page over the default 512,000-byte download ceiling. Retry with a one-time 4 MB limit for this item only, or paste the article text.";
            item.stageLabel = "Needs fix";
            notify(`Needs fix: "${item.title}" hit the 512 KB HTML limit.`, "gold");
            changed = true;
          } else if (item.blockerKind === null && /linkedin\.com\/posts/i.test(item.url)) {
            item.status = "needs_fix";
            item.blockerKind = "social_auth";
            item.blockerHeadline = "LinkedIn requires sign-in, so Holocron couldn't read this post automatically";
            item.blockerDetail = "Open the post, then paste the direct article URL or the post text below.";
            item.stageLabel = "Needs fix";
            changed = true;
          } else if (pInfo.canRunAnalysis || item.forceProcessNow) {
            item.status = "analyzing";
            item.progress = 52;
            item.stageLabel = `Analyzing via ${pInfo.shortLabel} · ${pInfo.activeModel}`;
            changed = true;
          } else {
            item.status = "waiting_for_inference";
            item.progress = 42;
            item.stageLabel = !pInfo.connected
              ? `Waiting — ${pInfo.shortLabel} not connected`
              : !pInfo.consented
                ? `Waiting — confirm ${pInfo.shortLabel} consent`
                : "Waiting — analysis paused";
            changed = true;
          }
        } else if (item.status === "analyzing") {
          if (!pInfo.canRunAnalysis && !item.forceProcessNow) {
            item.status = "waiting_for_inference";
            item.stageLabel = "Waiting — analysis paused";
            changed = true;
          } else {
            item.progress = (item.progress || 40) + 18;
            if (item.progress >= 100) {
              completeAnalysis(item);
            } else {
              item.stageLabel = `Analyzing via ${pInfo.shortLabel} · ${pInfo.activeModel}`;
            }
            changed = true;
          }
        }
        if (item.status !== prevStatus) {
          transitions.push({ id: item.id, from: prevStatus, to: item.status });
        }
      }

      if (changed) {
        emit("tick", { counts: counts(), transitions });
      }
    }

    // Actions for Engine
    function selectProvider(providerId) {
      if (!window.HolocronData.PROVIDERS[providerId]) return;
      state.engine.provider = providerId;
      state.engine.model = state.engine.providerState[providerId].selectedModel;
      notify(`Switched active engine to ${window.HolocronData.PROVIDERS[providerId].name} (${state.engine.model}). Applies to future attempts.`, "kyber");
      emit("engine", { provider: providerId });
    }

    function selectModel(slug) {
      const pId = state.engine.provider;
      const valid = window.HolocronData.PROVIDERS[pId].models.some((m) => m.slug === slug);
      if (!valid) return;
      state.engine.providerState[pId].selectedModel = slug;
      state.engine.model = slug;
      notify(`Model set to ${slug} for future analyses.`, "ok");
      emit("engine", { model: slug });
    }

    function refreshModels() {
      state.engine.modelRefreshState = "loading";
      emit("engine", { refresh: "loading" });
      setTimeout(() => {
        state.engine.modelRefreshState = "done";
        state.engine.lastModelRefreshedAt = `Today, ${formatTimeNow().slice(0, 5)}`;
        notify(`Refreshed ${activeProviderInfo().models.length} available models for ${activeProviderInfo().shortLabel}.`, "ok");
        emit("engine", { refresh: "done" });
      }, 650);
    }

    function toggleAnalysis() {
      state.engine.analysisEnabled = !state.engine.analysisEnabled;
      notify(
        state.engine.analysisEnabled
          ? "Background analysis resumed. Queued items will continue automatically."
          : "Background analysis paused. Links and local acquisition still save cleanly.",
        state.engine.analysisEnabled ? "ok" : "gold"
      );
      emit("engine", { analysisEnabled: state.engine.analysisEnabled });
    }

    function toggleConsent(providerId) {
      const ps = state.engine.providerState[providerId];
      if (!ps) return;
      ps.consented = !ps.consented;
      notify(
        ps.consented
          ? `Confirmed data-boundary consent for ${window.HolocronData.PROVIDERS[providerId].name}.`
          : `Consent paused for ${window.HolocronData.PROVIDERS[providerId].name}.`,
        ps.consented ? "ok" : "gold"
      );
      emit("engine", { consent: providerId });
    }

    function toggleConnection(providerId) {
      const ps = state.engine.providerState[providerId];
      if (!ps) return;
      ps.connected = !ps.connected;
      ps.statusNote = ps.connected
        ? (providerId === "chatgpt" ? "Connected via local chatgpt_auth session." : "Official agy CLI detected (v1.4.2). Isolated temp-dir mode ready.")
        : "Disconnected — reconnect to resume analysis with this provider.";
      emit("engine", { connection: providerId });
    }

    function setDepth(depth) {
      if (!window.HolocronData.DEPTH_PROFILES[depth]) return;
      state.engine.depth = depth;
      notify(`Explanation depth set to ${window.HolocronData.DEPTH_PROFILES[depth].label} for future analyses.`, "ok");
      emit("engine", { depth });
    }

    function setBudget(minutes) {
      state.engine.readingBudgetMinutes = Math.max(5, Math.min(60, Number(minutes) || 15));
      emit("engine", { budget: state.engine.readingBudgetMinutes });
    }

    function setSchedule(patch) {
      Object.assign(state.engine, patch);
      emit("engine", { schedule: true });
    }

    function toggleCapturePolicy(key) {
      if (key === "autoApprovePersonalLinks" || key === "respectPersonalRobots") {
        state.engine[key] = !state.engine[key];
        emit("engine", { policy: key });
      }
    }

    function revokeHost(host) {
      state.engine.approvedHosts = state.engine.approvedHosts.filter((h) => h !== host);
      notify(`Revoked saved approval for ${host}.`, "gold");
      emit("engine", { revokeHost: host });
    }

    // Reading & Library actions
    function markRead(itemId, isRead) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      item.opened = isRead === undefined ? true : Boolean(isRead);
      emit("state", { reason: "mark_read", itemId });
    }

    function markTodayRead(itemId) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      item.readDone = true;
      item.opened = true;
      item.dismissed = false;
      item.archivedReason = "read";
      item.archivedAt = formatTimeNow().slice(0, 5);
      notify(`Marked "${item.title}" as read · Saved in Archive`, "ok", {
        label: "Undo",
        onClick: () => restoreToToday(item.id),
      });
      emit("state", { reason: "mark_today_read", itemId });
    }

    function dismissFromToday(itemId) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      item.dismissed = true;
      item.readDone = false;
      item.archivedReason = "dismissed";
      item.archivedAt = formatTimeNow().slice(0, 5);
      notify(`Dismissed "${item.title}" · Recover anytime in Archive`, "default", {
        label: "Undo",
        onClick: () => restoreToToday(item.id),
      });
      emit("state", { reason: "dismiss", itemId });
    }

    function restoreToToday(itemId) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      item.dismissed = false;
      item.readDone = false;
      item.archivedReason = null;
      item.archivedAt = null;
      item.inToday = true;
      notify(`Restored "${item.title}" to Today`, "kyber");
      emit("state", { reason: "restore", itemId });
    }

    function giveFeedback(itemId, value) {
      const item = state.items.find((i) => i.id === itemId);
      if (!item) return;
      item.feedback = item.feedback === value ? null : value;
      notify(
        item.feedback === "more"
          ? "Feedback recorded: more like this (adjusts future selections visibly)."
          : item.feedback === "less"
            ? "Feedback recorded: less like this (reversible anytime)."
            : "Reading feedback cleared.",
        "default"
      );
      emit("state", { reason: "feedback", itemId });
    }

    function updateRating(itemId, dim, value) {
      const item = findItem(itemId);
      if (!item || !item.rating) return;
      const v = Math.max(1, Math.min(5, Number(value)));
      item.rating[dim] = Number(v.toFixed(1));
      item.rating.overall = Number(
        ((item.rating.quality + item.rating.novelty + item.rating.alignment + item.rating.usefulness) / 4).toFixed(1)
      );
      item.rating.ownerEdited = true;
      emit("state", { reason: "rating", itemId });
    }

    function savePrivateNote(itemId, note) {
      const item = findItem(itemId);
      if (!item) return;
      item.privateNote = note;
      emit("note", { itemId });
    }

    function searchLibrary(query, filters) {
      const q = String(query || "").trim().toLowerCase();
      const f = filters || {};
      const all = getAllItems();
      const matched = all.filter((item) => {
        if (f.status && f.status !== "all") {
          if (f.status === "working" && !["queued", "acquiring", "analyzing", "waiting_for_inference"].includes(item.status)) return false;
          if (f.status !== "working" && item.status !== f.status) return false;
        }
        if (f.topic && f.topic !== "all" && !item.topics.includes(f.topic)) return false;
        if (f.coverage && f.coverage !== "all" && item.coverage !== f.coverage) return false;
        if (f.domain && f.domain !== "all" && item.domain !== f.domain) return false;
        if (!q) return true;
        if (item._searchHay) return item._searchHay.includes(q);
        const hay = [
          item.title,
          item.publisher,
          item.authors,
          item.domain,
          item.topics.join(" "),
          item.briefSummary,
          item.detailedSummary,
          (item.takeaways || []).map((t) => t.text).join(" "),
          (item.claims || []).map((c) => c.text).join(" "),
          (item.passages || []).map((p) => p.text).join(" "),
          item.privateNote,
          item.url,
        ]
          .join(" ")
          .toLowerCase();
        return hay.includes(q);
      });

      const sort = f.sort || "recent";
      if (sort === "rating") {
        matched.sort((a, b) => ((b.rating && b.rating.overall) || 0) - ((a.rating && a.rating.overall) || 0));
      } else if (sort === "shortest") {
        matched.sort((a, b) => (a.readMinutes || 99) - (b.readMinutes || 99));
      } else if (sort === "title") {
        matched.sort((a, b) => a.title.localeCompare(b.title));
      }
      return matched;
    }

    function reset() {
      state = window.HolocronData.createInitialDataset();
      nextItemNum = 11;
      nextAttNum = 105;
      scaleMode = false;
      notify("Prototype dataset reset to initial synthetic state.", "kyber");
      emit("reset", {});
    }

    return {
      variantKey,
      getState: () => state,
      getAllItems,
      getScaleMode: () => scaleMode,
      setScaleMode,
      getItem: findItem,
      getKnowledgePage: (id) => state.knowledgePages.find((k) => k.id === id) || null,
      getTopicPage: (topic) => state.knowledgePages.find((k) => k.topic === topic) || null,
      getCounts: counts,
      getUsageSummary: usageSummary,
      getActiveProvider: activeProviderInfo,
      getToast: () => lastToast,
      subscribe: (fn) => {
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
      submitSingleUrl,
      submitBatch,
      submitPastedText,
      submitSocialPost,
      retryOversizeOnce,
      unblockWithInput,
      processNow,
      selectProvider,
      selectModel,
      refreshModels,
      toggleAnalysis,
      toggleConsent,
      toggleConnection,
      setDepth,
      setBudget,
      setSchedule,
      toggleCapturePolicy,
      revokeHost,
      markRead,
      markTodayRead,
      dismissFromToday,
      restoreToToday,
      giveFeedback,
      updateRating,
      savePrivateNote,
      searchLibrary,
      tick,
      reset,
    };
  }

  window.HolocronEngine = {
    createStore,
    analyzeCaptureInput,
    escapeHtml,
    formatBytes,
    normalizeUrl,
    hostOf,
    TEXT_MAX_CHARS,
    TEXT_MIN_CHARS,
  };
})();
