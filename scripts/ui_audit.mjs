#!/usr/bin/env node
/* Dev-only browser audit: Playwright (system Chrome) + axe-core.
   Starts the app on an isolated temporary data dir, opens each view in
   light/dark, runs axe, checks 320px overflow, and optionally saves
   screenshots (UI_AUDIT_SCREENSHOTS=/dir). Exits non-zero on critical or
   serious violations / horizontal overflow. Never touches real data. */

import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const VIEWS = ["chat", "lorebook", "wizard", "settings"];
// Mirrors --hover-hide-delay in style.css and CHAT_HEAD_HIDE_DELAY in chat.js.
const HOVER_HIDE_MS = 600;

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
  ].filter(Boolean);
  return candidates.find((p) => fs.existsSync(p)) || null;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function waitForServer(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(url + "/api/state");
      if (r.ok) return;
    } catch (_) { /* starting */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error("server did not become ready in time");
}

function loadAxe() {
  const axePath = path.join(ROOT, "node_modules", "axe-core", "axe.min.js");
  if (!fs.existsSync(axePath)) throw new Error("axe-core is not installed (run npm install)");
  return fs.readFileSync(axePath, "utf8");
}

async function main() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.log("ui-audit: no Chrome/Chromium found — skipped (set CHROME_PATH)");
    return 0;
  }
  let chromium;
  try {
    ({ chromium } = await import("playwright-core"));
  } catch (_) {
    console.log("ui-audit: playwright-core is not installed — skipped (run npm install)");
    return 0;
  }
  const axeSrc = loadAxe();
  const shotsDir = process.env.UI_AUDIT_SCREENSHOTS || "";
  if (shotsDir) fs.mkdirSync(shotsDir, { recursive: true });
  const tinyPng = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII=",
    "base64",
  );
  const iconPng = fs.readFileSync(path.join(ROOT, "web", "icons", "icon-192.png"));

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "lorewick-ui-audit-"));
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(
    "python3",
    ["run.py", "--no-browser", "--port", String(port)],
    { cwd: ROOT, env: { ...process.env, LOREWICK_DATA_DIR: tmpDir }, stdio: ["ignore", "ignore", "pipe"] },
  );
  let serverErr = "";
  server.stderr.on("data", (d) => { serverErr += String(d); });

  let browser;
  let failed = 0;
  try {
    await waitForServer(base);
    browser = await chromium.launch({
      executablePath: chromePath,
      headless: true,
      args: ["--no-sandbox", "--disable-gpu"],
    });
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, bypassCSP: true });
    const page = await ctx.newPage();
    const consoleErrors = [];
    page.on("pageerror", (e) => consoleErrors.push("pageerror: " + e.message));
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });

    await page.goto(base + "/", { waitUntil: "networkidle" });
    await page.addScriptTag({ content: axeSrc });

    const runAxe = async () => page.evaluate(async () => {
      const res = await window.axe.run(document, { resultTypes: ["violations"] });
      return res.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.length,
        targets: v.nodes.slice(0, 4).map((n) => n.target.join(" ")),
      }));
    });

    const setTheme = async (theme) => {
      await page.evaluate((t) => {
        localStorage.setItem("cm3-theme", t);
        document.documentElement.dataset.theme = t;
      }, theme);
      await page.waitForTimeout(120);
    };
    const showView = async (view) => {
      await page.evaluate((v) => {
        const btn = document.querySelector(`.nav-btn[data-view="${v}"]`);
        if (btn) btn.click();
      }, view);
      await page.waitForTimeout(280);
    };
    const revealChatHead = async (p = page) => {
      const st = await p.evaluate(() => {
        const head = document.querySelector("#view-chat .view-head");
        if (!head) return { collapsed: false, touch: false };
        return {
          collapsed: head.classList.contains("head-collapsed"),
          touch: matchMedia("(pointer: coarse)").matches || navigator.maxTouchPoints > 0,
        };
      });
      if (!st.collapsed) return;
      if (st.touch) await p.tap("#btn-chat-head").catch(() => p.click("#btn-chat-head"));
      else await p.hover("#chat-head-actions");
      await p.waitForTimeout(80);
    };

    const reportViolations = (label, violations) => {
      for (const v of violations) {
        const isBlocker = v.impact === "critical" || v.impact === "serious";
        if (isBlocker) failed += 1;
        console.log(`[${isBlocker ? "FAIL" : "warn"}] ${label}: ${v.impact} ${v.id} (${v.nodes}) — ${v.help}`);
        for (const t of v.targets) console.log(`       ${t}`);
      }
      if (!violations.length) console.log(`ok   ${label}`);
    };

    for (const theme of ["light", "dark"]) {
      await setTheme(theme);
      for (const view of VIEWS) {
        await showView(view);
        if (shotsDir) {
          await page.screenshot({ path: path.join(shotsDir, `${view}-${theme}.png`) });
        }
        reportViolations(`${theme}/${view}`, await runAxe());
      }
      // The new-chat dialog uses the shared choice cards — the exact surface
      // that once lost its card class and fell back to unstyled buttons.
      await showView("chat");
      await page.evaluate(() => document.getElementById("btn-profile-new")?.click());
      await page.waitForTimeout(250);
      const cards = await page.evaluate(() => {
        const list = [...document.querySelectorAll(".modal .card-opt")];
        return {
          count: list.length,
          styled: list.length > 0 && list.every((c) => getComputedStyle(c).display === "flex"),
        };
      });
      if (!cards.count || !cards.styled) {
        failed += 1;
        console.log(`[FAIL] ${theme}/modal-newchat: choice cards missing or unstyled`, cards);
      }
      if (shotsDir) {
        await page.screenshot({ path: path.join(shotsDir, `modal-newchat-${theme}.png`) });
      }
      reportViolations(`${theme}/modal-newchat`, await runAxe());
      await page.keyboard.press("Escape");
      await page.waitForTimeout(150);
    }

    // ------------------------------------------------------------------
    // Chat chrome: floating header, sidebar handle near edge (both modes),
    // thick scroll-down arrow with tail, waveform mic icons, shared send/stop.
    await showView("chat");
    const chatChrome = await page.evaluate(() => {
      const view = document.getElementById("view-chat");
      const head = view.querySelector(".view-head");
      const msgs = document.getElementById("messages");
      const vr = view.getBoundingClientRect();
      const hr = head.getBoundingClientRect();
      const mr = msgs.getBoundingClientRect();
      const hcs = getComputedStyle(head);
      const acs = getComputedStyle(head.querySelector(".head-actions"));
      const bottom = document.getElementById("btn-bottom");
      const bottomSvg = bottom?.querySelector("svg");
      const bottomPaths = bottom?.querySelectorAll("svg path").length || 0;
      const micSvg = document.getElementById("btn-mic")?.querySelector("svg");
      const wizMicSvg = document.getElementById("btn-wiz-mic")?.querySelector("svg");
      const send = document.getElementById("btn-send");
      const stop = document.getElementById("btn-stop");
      const wsend = document.getElementById("btn-wiz-chat-send");
      const wstop = document.getElementById("btn-wiz-chat-stop");
      const comp = document.querySelector("#view-chat .composer");
      const dock = document.getElementById("composer-dock");
      const compR = comp?.getBoundingClientRect();
      const vr2 = view.getBoundingClientRect();
      const dockCss = dock ? getComputedStyle(dock) : null;
      const micText = (document.getElementById("btn-mic")?.textContent || "").trim();
      const wmicText = (document.getElementById("btn-wiz-mic")?.textContent || "").trim();
      return {
        headPosition: hcs.position,
        headPointer: hcs.pointerEvents,
        actionsPointer: acs.pointerEvents,
        msgStartsAtTop: Math.abs(mr.top - vr.top) <= 1,
        headerOverlapsScrollArea: hr.top <= mr.top + 2 && hr.bottom > mr.top,
        msgPaddingTop: parseFloat(getComputedStyle(msgs).paddingTop),
        headHeight: Math.round(hr.height),
        bottomSvg: !!bottomSvg,
        bottomPaths,
        bottomStroke: bottomSvg?.getAttribute("stroke-width") || "",
        bottomText: (bottom?.textContent || "").trim(),
        micSvg: !!micSvg,
        wizMicSvg: !!wizMicSvg,
        micBars: (micSvg?.querySelector("path")?.getAttribute("d") || "")
          .split("M").length - 1,
        wizMicBars: (wizMicSvg?.querySelector("path")?.getAttribute("d") || "")
          .split("M").length - 1,
        micText,
        wmicText,
        sendSlotShared: !!send?.closest(".send-slot")
          && send.closest(".send-slot") === stop?.closest(".send-slot"),
        wizSlotShared: !!wsend?.closest(".send-slot")
          && wsend.closest(".send-slot") === wstop?.closest(".send-slot"),
        sendVisible: !!send && !send.classList.contains("hidden")
          && getComputedStyle(send).display !== "none",
        stopVisible: !!stop && !stop.classList.contains("hidden")
          && getComputedStyle(stop).display !== "none",
        wsendVisible: !!wsend && !wsend.classList.contains("hidden")
          && getComputedStyle(wsend).display !== "none",
        wstopVisible: !!wstop && !wstop.classList.contains("hidden")
          && getComputedStyle(wstop).display !== "none",
        palette: document.documentElement.dataset.palette || "",
        composerWidth: compR ? Math.round(compR.width) : 0,
        composerBottomGap: compR ? Math.round(vr2.bottom - compR.bottom) : 0,
        dockPadBottom: dockCss ? dockCss.paddingBottom : "",
        composerSpace: parseFloat(getComputedStyle(document.documentElement)
          .getPropertyValue("--chat-composer-space")) || 0,
        dockHeight: dock ? Math.round(dock.getBoundingClientRect().height) : 0,
        scrollBottomCss: bottom ? parseFloat(getComputedStyle(bottom).bottom) || 0 : 0,
        headBackgroundImage: hcs.backgroundImage,
        headBackgroundColor: hcs.backgroundColor,
        viewTitleFont: getComputedStyle(view.querySelector(".view-head h1")).fontFamily,
        bodyFont: getComputedStyle(document.body).fontFamily,
        titleHidden: view.querySelector(".view-head h1").classList.contains("title-hidden"),
        headCollapsed: head.classList.contains("head-collapsed"),
        toggleExpanded: document.getElementById("btn-chat-head")?.getAttribute("aria-expanded") || "",
        toggleDisplay: getComputedStyle(document.getElementById("btn-chat-head")).display,
        toggleWidth: Math.round(
          document.getElementById("btn-chat-head")?.getBoundingClientRect().width || 0),
        actionsWidth: Math.round(
          head.querySelector(".head-actions")?.getBoundingClientRect().width || 0),
        exportDisplay: getComputedStyle(document.getElementById("btn-export")).display,
        castVisible: (() => {
          const cast = document.getElementById("chat-cast");
          if (!cast) return false;
          const r = cast.getBoundingClientRect();
          return getComputedStyle(cast).display !== "none" && r.width > 0 && r.height > 0;
        })(),
        inputPlaceholder: document.getElementById("input")?.placeholder || "",
      };
    });
    if (chatChrome.headPosition !== "absolute" || chatChrome.headPointer !== "none"
        || chatChrome.actionsPointer !== "auto"
        || !chatChrome.msgStartsAtTop || !chatChrome.headerOverlapsScrollArea
        || chatChrome.msgPaddingTop < chatChrome.headHeight
        || chatChrome.headBackgroundImage !== "none"
        || chatChrome.headBackgroundColor !== "rgba(0, 0, 0, 0)"
        || !/Trebuchet/i.test(chatChrome.viewTitleFont)
        || chatChrome.viewTitleFont !== chatChrome.bodyFont
        || chatChrome.titleHidden
        || !/Ctrl\+↵/.test(chatChrome.inputPlaceholder)) {
      failed += 1;
      console.log("[FAIL] floating chat header", chatChrome);
    } else {
      console.log("ok   floating transparent header; titles use the name font");
    }
    if (!chatChrome.headCollapsed || chatChrome.toggleExpanded !== "false"
        || chatChrome.toggleDisplay === "none" || chatChrome.toggleWidth < 30
        || !chatChrome.castVisible || chatChrome.actionsWidth > 190
        || chatChrome.exportDisplay !== "none") {
      failed += 1;
      console.log("[FAIL] chat action field starts collapsed while cast stays visible", chatChrome);
    } else {
      console.log("ok   chat action field folds to the toggle while the scene cast stays visible");
    }
    await page.hover("#chat-head-actions");
    await page.waitForTimeout(90);
    const headHover = await page.evaluate(() => {
      const head = document.querySelector("#view-chat .view-head");
      const actions = head.querySelector(".head-actions");
      const exp = document.getElementById("btn-export");
      return {
        collapsed: head.classList.contains("head-collapsed"),
        expanded: document.getElementById("btn-chat-head")?.getAttribute("aria-expanded") || "",
        exportVisible: getComputedStyle(exp).display !== "none"
          && exp.getBoundingClientRect().width > 0,
        width: Math.round(actions.getBoundingClientRect().width),
      };
    });
    await page.mouse.move(2, 2);
    await page.waitForTimeout(100);
    const headStillOpen = await page.evaluate(() =>
      !document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    await page.waitForTimeout(HOVER_HIDE_MS + 100);
    const headFolded = await page.evaluate(() =>
      document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    if (headHover.collapsed || headHover.expanded !== "true" || !headHover.exportVisible
        || headHover.width < 300 || !headStillOpen || !headFolded) {
      failed += 1;
      console.log("[FAIL] chat header hover opens; closes 600ms after leave", {
        headHover, headStillOpen, headFolded,
      });
    } else {
      console.log("ok   chat header opens on hover and folds 600ms after the mouse leaves");
    }
    if (!chatChrome.bottomSvg || chatChrome.bottomPaths < 2
        || parseFloat(chatChrome.bottomStroke) < 2.2 || chatChrome.bottomText) {
      failed += 1;
      console.log("[FAIL] scroll-to-bottom thick tailed arrow", chatChrome);
    } else {
      console.log("ok   scroll-to-bottom thick arrow with tail");
    }
    if (!chatChrome.micSvg || !chatChrome.wizMicSvg || chatChrome.micBars < 4
        || chatChrome.wizMicBars < 4 || chatChrome.micText || chatChrome.wmicText) {
      failed += 1;
      console.log("[FAIL] waveform voice-input icons", chatChrome);
    } else {
      console.log("ok   voice-input buttons use simple waveform SVG");
    }
    if (!chatChrome.sendSlotShared || !chatChrome.wizSlotShared
        || !chatChrome.sendVisible || chatChrome.stopVisible
        || !chatChrome.wsendVisible || chatChrome.wstopVisible) {
      failed += 1;
      console.log("[FAIL] send/stop shared slot at rest", chatChrome);
    } else {
      console.log("ok   send and stop share one slot (one visible at rest)");
    }
    if (chatChrome.palette !== "everyday") {
      failed += 1;
      console.log("[FAIL] default palette is everyday", chatChrome.palette);
    } else {
      console.log("ok   default theme palette is everyday");
    }
    if (!(chatChrome.composerWidth <= 780 && chatChrome.composerWidth < 820)
        || chatChrome.composerBottomGap < 18
        || chatChrome.composerSpace < chatChrome.dockHeight + 20
        || chatChrome.scrollBottomCss < chatChrome.dockHeight + 12) {
      failed += 1;
      console.log("[FAIL] composer narrower with larger bottom gap / scroll button clear", chatChrome);
    } else {
      console.log("ok   composer narrower with larger bottom gap; scroll button clears dock");
    }
    const toggleOpenInfo = await page.evaluate(() => {
      const sb = document.querySelector(".sidebar").getBoundingClientRect();
      const b = document.getElementById("btn-collapse");
      const r = b.getBoundingClientRect();
      const sr = b.querySelector("svg")?.getBoundingClientRect();
      return {
        collapsed: document.body.classList.contains("side-collapsed"),
        left: Math.round(r.left),
        sideOffset: Math.round(r.left - sb.left),
        centerY: Math.round(r.top + r.height / 2),
        vh: window.innerHeight,
        width: Math.round(r.width),
        height: Math.round(r.height),
        iconCenterX: sr ? Math.abs((sr.left + sr.right) / 2 - (r.left + r.right) / 2) : 99,
        iconCenterY: sr ? Math.abs((sr.top + sr.bottom) / 2 - (r.top + r.bottom) / 2) : 99,
      };
    });
    await page.click("#btn-collapse");
    await page.waitForTimeout(340);
    const toggleClosedInfo = await page.evaluate(() => {
      const b = document.getElementById("btn-collapse");
      const r = b.getBoundingClientRect();
      const cs = getComputedStyle(b);
      return {
        collapsed: document.body.classList.contains("side-collapsed"),
        left: Math.round(r.left),
        centerY: Math.round(r.top + r.height / 2),
        vh: window.innerHeight,
        position: cs.position,
        bg: cs.backgroundColor,
        backdrop: cs.backdropFilter || cs.webkitBackdropFilter || "",
      };
    });
    await page.click("#btn-collapse");
    await page.waitForTimeout(340);
    if (toggleOpenInfo.collapsed || toggleOpenInfo.sideOffset > 6
        || toggleOpenInfo.iconCenterX > 1.5 || toggleOpenInfo.iconCenterY > 1.5
        || !toggleClosedInfo.collapsed || toggleClosedInfo.position !== "fixed"
        || toggleClosedInfo.left > 4
        || Math.abs(toggleClosedInfo.centerY - toggleClosedInfo.vh / 2) > 2
        || !/blur/.test(toggleClosedInfo.backdrop)
        || !/(\/|rgba\()/.test(toggleClosedInfo.bg)
        || !(await page.evaluate(() => !document.body.classList.contains("side-collapsed")))) {
      failed += 1;
      console.log("[FAIL] sidebar toggle edge placement (both modes)", { toggleOpenInfo, toggleClosedInfo });
    } else {
      console.log("ok   sidebar toggle sits closer to the edge in open/closed modes; icon centered");
    }

    // Version lives in Settings → About, never on the main screen.
    await showView("settings");
    const about = await page.evaluate(() => ({
      mainVersion: !!document.getElementById("app-version"),
      aboutCard: !!document.getElementById("about-card"),
      version: document.getElementById("about-version")?.textContent || "",
      github: !!document.querySelector('#about-card a[href^="https://github.com/"]'),
    }));
    if (about.mainVersion || !about.aboutCard || !/^v\d/.test(about.version) || !about.github) {
      failed += 1;
      console.log("[FAIL] settings about/version", about);
    } else {
      console.log("ok   settings about + version in About");
    }

    const settingsScroll = await page.evaluate(() => {
      const sc = document.querySelector("#view-settings .view-scroll");
      if (!sc) return null;
      const r = sc.getBoundingClientRect();
      return {
        top: Math.round(r.top),
        height: Math.round(r.height),
        vh: window.innerHeight,
        scrollable: sc.scrollHeight > sc.clientHeight,
      };
    });
    if (!settingsScroll || settingsScroll.top !== 0
        || Math.abs(settingsScroll.height - settingsScroll.vh) > 1
        || !settingsScroll.scrollable) {
      failed += 1;
      console.log("[FAIL] settings full-height scroll", settingsScroll);
    } else {
      console.log("ok   settings scrolls edge-to-edge");
    }

    // Persona settings are gone: the shared character library supplies the
    // roleplay player's name and avatar instead.
    const noPersona = await page.evaluate(async () => {
      const st = await (await fetch("/api/state")).json();
      return {
        card: !!document.getElementById("persona-card"),
        name: !!document.getElementById("cfg-persona-name"),
        avatar: !!document.getElementById("persona-avatar-file"),
        state: "persona" in st,
      };
    });
    if (noPersona.card || noPersona.name || noPersona.avatar || noPersona.state) {
      failed += 1;
      console.log("[FAIL] removed persona settings", noPersona);
    } else {
      console.log("ok   persona settings removed; characters drive roleplay identity");
    }

    // Empty library: both role pickers offer creating characters in the Wizard.
    await showView("lorebook");
    const emptyWorldUi = await page.evaluate(async () => {
      const lib = await (await fetch("/api/characters/library")).json();
      const userBtn = document.getElementById("btn-user-add");
      return {
        empty: (lib.characters || []).length === 0,
        userHidden: !!userBtn && userBtn.classList.contains("hidden"),
      };
    });
    if (emptyWorldUi.empty) {
      await page.evaluate(() => document.getElementById("btn-ch-add").click());
      await page.waitForSelector(".modal .primary", { timeout: 3000 }).catch(() => {});
      const emptyPrompt = await page.evaluate(() => ({
        modal: !!document.querySelector(".modal"),
        hint: (document.querySelector(".modal .card-body")?.textContent || "").trim(),
        submit: (document.querySelector(".modal .primary")?.textContent || "").trim(),
      }));
      await page.keyboard.press("Escape");
      await page.waitForTimeout(150);
      if (!emptyWorldUi.userHidden || !emptyPrompt.modal || !emptyPrompt.hint
          || !emptyPrompt.submit) {
        failed += 1;
        console.log("[FAIL] empty character library Wizard prompt", { emptyWorldUi, emptyPrompt });
      } else {
        console.log("ok   empty character library offers creating cards in the Wizard");
      }
    } else {
      failed += 1;
      console.log("[FAIL] expected an empty character library at audit start", emptyWorldUi);
    }

    // Story picker: a custom listbox (not a native <select>) built from the
    // active palette tokens, keyboard-accessible, switching stories in place.
    const profState = await (await fetch(base + "/api/state")).json();
    const originalProfile = profState.profiles.find((p) => p.id === profState.active_profile)
      || profState.profiles[0];
    const createdProf = await (await fetch(base + "/api/profile/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Picker Audit", mode: "roleplay" }),
    })).json();
    const testProfileId = createdProf.active_profile;
    const originalName = originalProfile.name || originalProfile.id;
    await page.reload({ waitUntil: "networkidle" });
    await page.addScriptTag({ content: axeSrc });
    await page.waitForFunction(
      () => document.getElementById("profile-trigger-name")?.textContent === "Picker Audit",
      { timeout: 3000 },
    ).catch(() => {});
    const readPicker = () => page.evaluate(() => {
      const trigger = document.getElementById("profile-trigger");
      const menu = document.getElementById("profile-menu");
      const active = menu.querySelector(".profile-option.active");
      const cs = getComputedStyle(menu);
      const ct = getComputedStyle(trigger);
      return {
        hidden: menu.hidden,
        expanded: trigger.getAttribute("aria-expanded"),
        options: menu.querySelectorAll(".profile-option").length,
        selected: active?.getAttribute("aria-selected") === "true",
        triggerBg: ct.backgroundImage,
        menuBg: cs.backgroundColor,
        radius: cs.borderRadius,
        activeBg: active ? getComputedStyle(active).backgroundColor : "",
        activeColor: active ? getComputedStyle(active).color : "",
      };
    });
    await setTheme("light");
    await page.click("#profile-trigger");
    await page.waitForFunction(() => !document.getElementById("profile-menu")?.hidden)
      .catch(() => {});
    const pickerLight = await readPicker();
    reportViolations("light/profile-picker", await runAxe());
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "profile-picker-light.png") });
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(140);
    const pickerClosed = await page.evaluate(() => ({
      hidden: document.getElementById("profile-menu")?.hidden,
      expanded: document.getElementById("profile-trigger")?.getAttribute("aria-expanded"),
      focus: document.activeElement?.id || "",
    }));
    await setTheme("dark");
    await page.click("#profile-trigger");
    await page.waitForFunction(() => !document.getElementById("profile-menu")?.hidden)
      .catch(() => {});
    const pickerDark = await readPicker();
    reportViolations("dark/profile-picker", await runAxe());
    await page.keyboard.press("Escape");
    await page.waitForTimeout(120);
    if (pickerLight.hidden !== false || pickerLight.expanded !== "true"
        || pickerLight.options !== 2 || !pickerLight.selected
        || !String(pickerLight.triggerBg).includes("gradient")
        || pickerLight.radius !== "12px"
        || pickerLight.menuBg === pickerDark.menuBg
        || pickerLight.triggerBg === pickerDark.triggerBg
        || pickerClosed.hidden !== true || pickerClosed.expanded !== "false"
        || pickerClosed.focus !== "profile-trigger") {
      failed += 1;
      console.log("[FAIL] profile picker styles/state", {
        pickerLight, pickerDark, pickerClosed,
      });
    } else {
      console.log("ok   profile picker is themed, custom and keyboard-closable");
    }
    await page.click("#profile-trigger");
    await page.waitForFunction(() => !document.getElementById("profile-menu")?.hidden)
      .catch(() => {});
    await page.click(`#profile-menu .profile-option[data-id="${originalProfile.id}"]`);
    await page.waitForFunction(async (id) => {
      const st = await (await fetch("/api/state")).json();
      return st.active_profile === id;
    }, originalProfile.id, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction(
      (name) => document.getElementById("profile-trigger-name")?.textContent === name,
      originalName,
      { timeout: 3000 },
    ).catch(() => {});
    const switchedBack = await page.evaluate(() =>
      document.getElementById("profile-trigger-name")?.textContent || "");
    if (switchedBack !== originalName) {
      failed += 1;
      console.log("[FAIL] profile picker switch", { switchedBack, originalName });
    } else {
      console.log("ok   profile picker switches the active story");
    }
    await fetch(base + "/api/profile/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: testProfileId }),
    });

    // Mouse click on a nav button followed by Shift must not paint a ring.
    await page.locator('.nav-btn[data-view="lorebook"]').click();
    await page.waitForTimeout(150);
    await page.keyboard.down("Shift");
    await page.waitForTimeout(80);
    const shiftFrame = await page.evaluate(() => {
      const ae = document.activeElement;
      const outlined = [...document.querySelectorAll("button")].filter((b) => {
        const s = getComputedStyle(b);
        return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0;
      }).length;
      const st = ae && ae !== document.body ? getComputedStyle(ae) : null;
      return { tag: ae?.tagName || "", outline: st ? st.outlineStyle : "none", outlined };
    });
    await page.keyboard.up("Shift");
    if (shiftFrame.outlined || (shiftFrame.tag === "BUTTON" && shiftFrame.outline !== "none")) {
      failed += 1;
      console.log("[FAIL] shift focus frame", shiftFrame);
    } else {
      console.log("ok   Shift after pointer click: no focus frame");
    }

    // Typing anywhere in World focuses the search field.
    await page.evaluate(() => document.activeElement?.blur?.());
    await page.keyboard.press("a");
    await page.waitForTimeout(150);
    const worldType = await page.evaluate(() => ({
      id: document.activeElement?.id || "",
      value: document.getElementById("lb-filter")?.value || "",
    }));
    if (worldType.id !== "lb-filter" || !worldType.value.includes("a")) {
      failed += 1;
      console.log("[FAIL] world type-to-search", worldType);
    } else {
      console.log("ok   world type-to-search");
    }
    await page.fill("#lb-filter", "");
    await page.waitForTimeout(100);
    const worldFoldsDesktop = await page.evaluate(() => {
      const hints = document.getElementById("lb-hints");
      const tags = document.getElementById("lb-tags-fold");
      return {
        hintsOpen: !!hints?.open,
        hintsBody: Math.round(hints?.getBoundingClientRect().height || 0),
        tagsHidden: !!tags?.hidden,
        tagsOpen: !!tags && !tags.hidden && tags.open,
        tagsCount: document.querySelectorAll("#lb-tags .tag").length,
      };
    });
    if (!worldFoldsDesktop.hintsOpen || worldFoldsDesktop.hintsBody < 40
        || (!worldFoldsDesktop.tagsHidden && !worldFoldsDesktop.tagsOpen)) {
      failed += 1;
      console.log("[FAIL] world hints/tags fold open on desktop", worldFoldsDesktop);
    } else {
      console.log("ok   world hints and tags unfold by default on desktop");
    }

    // Typing in Wizard focuses the chat composer or the questionnaire textarea.
    await showView("wizard");
    await page.evaluate(() => {
      document.querySelector('.wiz-tab[data-wmode="chat"]')?.click();
      document.activeElement?.blur?.();
    });
    await page.waitForTimeout(120);
    await page.keyboard.press("q");
    await page.waitForTimeout(120);
    const wizChat = await page.evaluate(() => ({
      id: document.activeElement?.id || "",
      value: document.getElementById("wiz-chat-input")?.value || "",
    }));
    if (wizChat.id !== "wiz-chat-input" || !wizChat.value.includes("q")) {
      failed += 1;
      console.log("[FAIL] wizard chat type-to-focus", wizChat);
    } else {
      console.log("ok   wizard chat type-to-focus");
    }
    await page.fill("#wiz-chat-input", "");
    await page.evaluate(() => {
      document.querySelector('.wiz-tab[data-wmode="form"]')?.click();
      document.activeElement?.blur?.();
    });
    await page.waitForTimeout(150);
    await page.keyboard.press("w");
    await page.waitForTimeout(120);
    const wizForm = await page.evaluate(() => ({
      id: document.activeElement?.id || "",
      value: document.getElementById("wiz-answer")?.value || "",
      hidden: document.getElementById("wiz-answer")?.classList.contains("hidden") || false,
    }));
    if (wizForm.id !== "wiz-answer" || wizForm.hidden || !wizForm.value.includes("w")) {
      failed += 1;
      console.log("[FAIL] wizard form type-to-focus", wizForm);
    } else {
      console.log("ok   wizard form type-to-focus");
    }
    await page.fill("#wiz-answer", "");

    // Global type-to-focus also covers Chat, Settings and priority: a lower-
    // priority filter field in Chat loses to the composer (data-type-focus).
    await showView("chat");
    await page.evaluate(() => {
      const sec = document.getElementById("view-chat");
      const low = document.createElement("input");
      low.id = "audit-chat-filter";
      low.type = "search";
      low.placeholder = "filter";
      low.style.cssText = "position:fixed;top:180px;left:420px;width:140px;z-index:2";
      sec.insertBefore(low, document.getElementById("messages"));
      document.activeElement?.blur?.();
    });
    await page.waitForTimeout(120);
    await page.keyboard.press("y");
    await page.waitForTimeout(120);
    const chatType = await page.evaluate(() => ({
      id: document.activeElement?.id || "",
      value: document.getElementById("input")?.value || "",
      filter: document.getElementById("audit-chat-filter")?.value || "",
    }));
    if (chatType.id !== "input" || !chatType.value.includes("y") || chatType.filter !== "") {
      failed += 1;
      console.log("[FAIL] chat type-to-focus / priority", chatType);
    } else {
      console.log("ok   chat composer type-to-focus beats lower-priority field");
    }
    await page.evaluate(() => {
      document.getElementById("audit-chat-filter")?.remove();
      const inp = document.getElementById("input");
      inp.value = "";
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    });

    await showView("settings");
    const prevUrlField = await page.evaluate(() => {
      const field = document.getElementById("cfg-url");
      field.scrollIntoView({ block: "center" });
      document.activeElement?.blur?.();
      return field.value;
    });
    await page.waitForTimeout(150);
    await page.keyboard.press("s");
    await page.waitForTimeout(120);
    const settingsType = await page.evaluate(() => ({
      id: document.activeElement?.id || "",
      value: document.getElementById("cfg-url")?.value || "",
    }));
    if (settingsType.id !== "cfg-url"
        || settingsType.value !== prevUrlField + "s") {
      failed += 1;
      console.log("[FAIL] settings type-to-focus", settingsType, prevUrlField);
    } else {
      console.log("ok   settings type-to-focus");
    }
    await page.evaluate((v) => {
      const field = document.getElementById("cfg-url");
      field.value = v;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      field.blur();
    }, prevUrlField);

    // Scrolled far down, the on-screen field is chosen — not the top one.
    const scrolledPrev = await page.evaluate(() => {
      document.getElementById("cfg-lock-pass").scrollIntoView({ block: "center" });
      document.activeElement?.blur?.();
      return document.getElementById("cfg-lock-pass").value;
    });
    await page.waitForTimeout(150);
    await page.keyboard.press("t");
    await page.waitForTimeout(120);
    const scrolledType = await page.evaluate(() => {
      const ae = document.activeElement;
      return {
        id: ae?.id || "",
        value: document.getElementById("cfg-lock-pass")?.value || "",
      };
    });
    if (scrolledType.id !== "cfg-lock-pass"
        || scrolledType.value !== scrolledPrev + "t") {
      failed += 1;
      console.log("[FAIL] settings scrolled type-to-focus", scrolledType);
    } else {
      console.log("ok   type-to-focus picks the field visible after scrolling");
    }
    await page.fill("#cfg-lock-pass", scrolledPrev);
    await page.evaluate(() => document.activeElement?.blur?.());

    // Narrow viewport: no horizontal page overflow on any tab.
    await page.setViewportSize({ width: 320, height: 700 });
    for (const view of VIEWS) {
      await showView(view);
      const info = await page.evaluate(() => {
        const w = document.documentElement.clientWidth;
        const clipped = (el) => {
          for (let a = el.parentElement; a; a = a.parentElement) {
            const st = getComputedStyle(a);
            if (/(hidden|clip|auto|scroll)/.test(st.overflowX)) return true;
          }
          return false;
        };
        const over = [...document.querySelectorAll("body *")].filter((e) => {
          const r = e.getBoundingClientRect();
          const st = getComputedStyle(e);
          return r.width > 0 && r.right > w + 1 && st.position !== "fixed"
            && !e.closest(".sidebar") && !clipped(e);
        }).slice(0, 5).map((e) => `${e.tagName}.${String(e.className).replace(/\s+/g, ".")} right=${Math.round(e.getBoundingClientRect().right)}`);
        return { overflow: document.documentElement.scrollWidth > w + 1, over };
      });
      if (info.overflow || info.over.length) {
        failed += 1;
        console.log(`[FAIL] mobile-320/${view}: ${JSON.stringify(info)}`);
      } else {
        console.log(`ok   mobile-320/${view}`);
      }
      if (shotsDir) {
        await page.screenshot({ path: path.join(shotsDir, `mobile-${view}.png`) });
      }
    }

    // World → Character picker with dozens of library cards: the modal must
    // stay inside the viewport and scroll, filter, multi-select and batch-add.
    await page.setViewportSize({ width: 1440, height: 900 });
    for (let i = 1; i <= 24; i++) {
      const name = `Library ${String(i).padStart(2, "0")}`;
      const imp = await fetch(base + "/api/characters/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          data: {
            name,
            tags: ["test"],
            description: "A long library description meant to check card clamping. ".repeat(3),
          },
        }),
      });
      const j = await imp.json();
      await fetch(base + "/api/characters/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: j.id }),
      });
    }
    await page.reload({ waitUntil: "networkidle" });
    await page.addScriptTag({ content: axeSrc });
    await setTheme("light");
    await showView("lorebook");
    await page.evaluate(() => document.getElementById("btn-ch-add")?.click());
    await page.waitForSelector(".modal .card-opt", { timeout: 5000 }).catch(() => {});
    await page.waitForTimeout(200);
    const picker = await page.evaluate(() => {
      const modal = document.querySelector(".modal");
      const body = document.querySelector(".modal-body");
      const cards = [...document.querySelectorAll(".modal .card-opt")];
      return {
        cards: cards.length,
        search: !!document.querySelector(".modal .card-search"),
        fits: !!modal && modal.getBoundingClientRect().height <= window.innerHeight * 0.87 + 1,
        scrollable: !!body && body.scrollHeight > body.clientHeight,
      };
    });
    if (picker.cards !== 25 || !picker.search || !picker.fits || !picker.scrollable) {
      failed += 1;
      console.log("[FAIL] library picker layout", picker);
    } else {
      console.log("ok   library picker layout (24 cards, scroll, search)");
    }
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "library-picker-light.png") });
    }
    reportViolations("light/library-picker", await runAxe());

    // Hover actions on a picker card: appear on hover, edit opens a nested
    // modal (Escape closes only the top one), duplicate adds a library copy,
    // delete asks for confirmation and removes it again.
    const firstOpt = page.locator(".modal .card-opt-wrap").first();
    const actionsHidden = await firstOpt.evaluate((wrapEl) =>
      getComputedStyle(wrapEl.querySelector(".card-opt-actions")).opacity);
    await firstOpt.hover();
    await page.waitForTimeout(220);
    const hoverActions = await firstOpt.evaluate((wrapEl) => ({
      opacity: getComputedStyle(wrapEl.querySelector(".card-opt-actions")).opacity,
      ids: [...wrapEl.querySelectorAll(".card-act")].map((b) => b.dataset.action),
    }));
    if (actionsHidden !== "0" || hoverActions.opacity !== "1"
        || hoverActions.ids.join(",") !== "edit,duplicate,export,delete") {
      failed += 1;
      console.log("[FAIL] library card hover actions", { actionsHidden, hoverActions });
    } else {
      console.log("ok   library card hover actions");
    }

    await firstOpt.locator('[data-action="edit"]').click();
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 2,
      { timeout: 3000 },
    ).catch(() => {});
    const editStack = await page.evaluate(() => {
      const modals = [...document.querySelectorAll(".modal")];
      const top = modals[modals.length - 1];
      return {
        count: modals.length,
        title: top?.querySelector(".modal-head span")?.textContent || "",
        importBtn: !!top?.querySelector('[data-extra-action="import-card"]'),
        actions: [...(top?.querySelectorAll(".modal-actions button") || [])]
          .map((b) => b.textContent || ""),
      };
    });
    await page.keyboard.press("Escape");
    await page.waitForTimeout(220);
    const afterEditClose = await page.evaluate(() => ({
      modals: document.querySelectorAll(".modal").length,
      cards: document.querySelectorAll(".modal .card-opt").length,
    }));
    if (editStack.count !== 2 || editStack.title !== "Edit character"
        || !editStack.importBtn
        || !editStack.actions.some((label) => label.includes("Import character"))
        || afterEditClose.modals !== 1 || afterEditClose.cards !== 25) {
      failed += 1;
      console.log("[FAIL] picker edit nested modal", { editStack, afterEditClose });
    } else {
      console.log("ok   picker edit opens nested modal with import button; Escape closes top only");
    }

    const firstName = await page.locator(".modal .card-opt").nth(1).locator(".card-label").textContent();
    await firstOpt.locator('[data-action="duplicate"]').click();
    await page.waitForFunction(
      () => document.querySelectorAll(".modal .card-opt").length === 26,
      { timeout: 4000 },
    ).catch(() => {});
    const dupName = await page.locator(".modal .card-opt").nth(1).locator(".card-label").textContent();
    if (!dupName.includes("(copy)") || dupName === firstName) {
      failed += 1;
      console.log("[FAIL] picker duplicate", { firstName, dupName });
    } else {
      console.log("ok   picker duplicate creates a library copy");
    }

    await firstOpt.locator('[data-action="delete"]').click();
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 2,
      { timeout: 3000 },
    ).catch(() => {});
    await page.locator(".modal-backdrop").last().locator(".primary").click();
    await page.waitForFunction(
      () => document.querySelectorAll(".modal .card-opt").length === 25,
      { timeout: 4000 },
    ).catch(() => {});
    const afterDelete = await page.evaluate(() =>
      document.querySelectorAll(".modal .card-opt").length);
    if (afterDelete !== 25) {
      failed += 1;
      console.log("[FAIL] picker delete expected 25 cards, got", afterDelete);
    } else {
      console.log("ok   picker delete removes the card after confirm");
    }

    await page.fill(".modal .card-search", "Library 12");
    await page.waitForTimeout(120);
    const visible = await page.evaluate(() =>
      [...document.querySelectorAll(".modal .card-opt")]
        .filter((c) => !c.classList.contains("hidden")).length,
    );
    if (visible !== 1) {
      failed += 1;
      console.log("[FAIL] library picker search expected 1 visible, got", visible);
    } else {
      console.log("ok   library picker search");
    }
    await page.fill(".modal .card-search", "");
    await page.waitForTimeout(120);
    await page.evaluate(() => {
      const cards = [...document.querySelectorAll(".modal .card-opt")];
      cards[1]?.click();
      cards[2]?.click();
    });
    await page.waitForTimeout(150);
    const pressed = await page.evaluate(() =>
      [...document.querySelectorAll(".modal .card-opt")]
        .filter((c) => c.getAttribute("aria-pressed") === "true").length,
    );
    if (pressed !== 2) {
      failed += 1;
      console.log("[FAIL] library picker multi-select expected 2, got", pressed);
    } else {
      console.log("ok   library picker multi-select");
    }
    const libBeforeBatch = await (await fetch(base + "/api/characters/library")).json();
    const libCountBeforeBatch = (libBeforeBatch.characters || []).length;
    await page.click(".modal .primary");
    await page.waitForTimeout(400);
    const state = await (await fetch(base + "/api/state")).json();
    const storyCount = (state.characters || []).length;
    const libAfterBatchRes = await (await fetch(base + "/api/characters/library")).json();
    const libAfterBatch = libAfterBatchRes.characters || [];
    const libBatchNames = libAfterBatch.map((c) => c.name);
    if (
      storyCount !== 2 ||
      libAfterBatch.length !== libCountBeforeBatch ||
      new Set(libBatchNames).size !== libBatchNames.length
    ) {
      failed += 1;
      console.log("[FAIL] library picker batch add expected 2 story cards, got", {
        storyCount,
        libCountBefore: libCountBeforeBatch,
        libCountAfter: libAfterBatch.length,
        uniqueNames: new Set(libBatchNames).size,
      });
    } else {
      console.log("ok   library picker batch add (2 cards, no library duplicates)");
    }

    // Character avatar is managed inside the editor: the card has no avatar
    // action buttons; clicking the avatar field opens the crop editor, save
    // applies it immediately, and remove clears it on save.
    await showView("lorebook");
    const cardActionLabels = await page.evaluate(() =>
      [...document.querySelectorAll("#lb-list .card .card-actions button")]
        .map((b) => (b.title || b.getAttribute("aria-label") || "").trim()),
    );
    const cardOverlay = await page.evaluate(() => {
      const card = document.querySelector("#lb-list .card");
      const tools = card?.querySelector(":scope > .msg-tools");
      return {
        overlay: !!tools && getComputedStyle(tools).position === "absolute",
        inside: !!tools && tools.parentElement === card,
        buttons: tools ? tools.querySelectorAll("button").length : 0,
      };
    });
    if (cardActionLabels.some((label) => label.includes("Avatar"))
        || !cardOverlay.overlay || !cardOverlay.inside || cardOverlay.buttons < 2) {
      failed += 1;
      console.log("[FAIL] card actions overlay style", { cardActionLabels, cardOverlay });
    } else {
      console.log("ok   card actions use the in-card overlay toolbar (no avatar button)");
    }
    await page.locator("#lb-list .card").first().hover();
    await page.waitForTimeout(180);
    await page.locator('#lb-list .card .card-actions [data-action="edit"]').first().click();
    await page.waitForFunction(() => {
      const heads = [...document.querySelectorAll(".modal .modal-head span")];
      return heads.some((h) => h.textContent === "Edit character");
    }, { timeout: 3000 }).catch(() => {});
    const editorAvatarInitial = await page.evaluate(() => {
      const modals = [...document.querySelectorAll(".modal")];
      const top = modals[modals.length - 1];
      return {
        pick: !!top?.querySelector(".char-avatar-pick"),
        removeHidden: top?.querySelector(".char-avatar-remove")?.hidden ?? null,
        hasImg: !!top?.querySelector(".char-avatar-preview img"),
      };
    });
    const pickAvatarInEditor = async () => {
      const [chooser] = await Promise.all([
        page.waitForEvent("filechooser"),
        page.locator(".modal .char-avatar-pick").last().click(),
      ]);
      await chooser.setFiles({
        name: "character.png",
        mimeType: "image/png",
        buffer: iconPng,
      });
      await page.waitForSelector(".avatar-crop-stage", { timeout: 5000 }).catch(() => {});
      await page.locator(".modal-backdrop").last().locator(".primary").click();
      await page.waitForFunction(
        () => document.querySelectorAll(".modal-backdrop").length === 1,
        { timeout: 4000 },
      ).catch(() => {});
    };
    await pickAvatarInEditor();
    await page.waitForFunction(() => {
      const img = document.querySelector(".modal .char-avatar-preview img");
      return !!img && img.complete && img.naturalWidth > 0;
    }, { timeout: 4000 }).catch(() => {});
    const afterFirstCrop = await page.evaluate(() => {
      const top = [...document.querySelectorAll(".modal")].at(-1);
      const img = top?.querySelector(".char-avatar-preview img");
      return {
        img: !!img && img.complete && img.naturalWidth > 0,
        removeHidden: top?.querySelector(".char-avatar-remove")?.hidden ?? null,
      };
    });
    await page.locator(".modal .char-avatar-remove").click();
    const afterRemoveClick = await page.evaluate(() => {
      const top = [...document.querySelectorAll(".modal")].at(-1);
      const img = top?.querySelector(".char-avatar-preview img");
      return {
        img: !!img,
        removeHidden: top?.querySelector(".char-avatar-remove")?.hidden ?? null,
        fallback: (top?.querySelector(".char-avatar-preview")?.textContent || "").trim(),
      };
    });
    await pickAvatarInEditor();
    await page.click(".modal .primary");
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 5000 },
    ).catch(() => {});
    await page.waitForFunction(() => {
      const img = document.querySelector("#lb-list .card .card-avatar img");
      return !!img && img.complete && img.naturalWidth > 0;
    }, { timeout: 5000 }).catch(() => {});
    const worldAvatarNow = await page.evaluate(() => {
      const img = document.querySelector("#lb-list .card .card-avatar img");
      return {
        hasImg: !!img,
        loaded: !!img && img.complete && img.naturalWidth > 0,
        modals: document.querySelectorAll(".modal-backdrop").length,
      };
    });
    if (!editorAvatarInitial.pick || editorAvatarInitial.removeHidden !== true
        || editorAvatarInitial.hasImg || !afterFirstCrop.img
        || afterFirstCrop.removeHidden !== false || afterRemoveClick.img
        || afterRemoveClick.removeHidden !== true || !afterRemoveClick.fallback
        || !worldAvatarNow.hasImg || !worldAvatarNow.loaded
        || worldAvatarNow.modals !== 0) {
      failed += 1;
      console.log("[FAIL] editor avatar flow", {
        editorAvatarInitial, afterFirstCrop, afterRemoveClick, worldAvatarNow,
      });
    } else {
      console.log("ok   editor avatar pick/crop/remove + immediate World update");
    }

    // Removing the avatar in the editor also persists on save.
    await page.locator("#lb-list .card").first().hover();
    await page.waitForTimeout(180);
    await page.locator('#lb-list .card .card-actions [data-action="edit"]').first().click();
    await page.waitForFunction(() => {
      const heads = [...document.querySelectorAll(".modal .modal-head span")];
      return heads.some((h) => h.textContent === "Edit character");
    }, { timeout: 3000 }).catch(() => {});
    await page.waitForFunction(() => {
      const top = [...document.querySelectorAll(".modal")].at(-1);
      const btn = top?.querySelector(".char-avatar-remove");
      return btn && !btn.hidden;
    }, { timeout: 4000 }).catch(() => {});
    await page.locator(".modal .char-avatar-remove").click();
    await page.click(".modal .primary");
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 5000 },
    ).catch(() => {});
    await page.waitForFunction(() => {
      const box = document.querySelector("#lb-list .card .card-avatar");
      return !!box && !box.querySelector("img") && !!box.textContent.trim();
    }, { timeout: 5000 }).catch(() => {});
    const worldAvatarCleared = await page.evaluate(() => {
      const box = document.querySelector("#lb-list .card .card-avatar");
      return {
        hasImg: !!box?.querySelector("img"),
        fallback: (box?.textContent || "").trim(),
      };
    });
    if (worldAvatarCleared.hasImg || !worldAvatarCleared.fallback) {
      failed += 1;
      console.log("[FAIL] editor avatar remove on save", worldAvatarCleared);
    } else {
      console.log("ok   editor removes the avatar on save");
    }

    // New character flow: the editor's Import button fills every field from
    // a JSON card, the user edits the name before saving, and hidden card
    // data (character_book) survives into the saved card.
    await showView("lorebook");
    await page.evaluate(() => document.getElementById("btn-ch-add")?.click());
    await page.waitForSelector(".modal .card-opt", { timeout: 4000 }).catch(() => {});
    await page.locator(".modal .card-opt").first().click();
    await page.click(".modal .primary");
    await page.waitForFunction(() => {
      const heads = [...document.querySelectorAll(".modal .modal-head span")];
      return heads.some((h) => h.textContent === "New character");
    }, { timeout: 4000 }).catch(() => {});
    const importCardJson = {
      spec: "char_card_v2",
      spec_version: "1.0",
      data: {
        name: "Imported Hero",
        tags: ["imported", "hero"],
        description: "Imported description",
        personality: "Calm",
        scenario: "Forest",
        first_mes: "Hello!",
        mes_example: "Example",
        creator_notes: "Notes",
        system_prompt: "System",
        creator: "Tester",
        character_version: "1.2",
        character_book: { entries: [{ keys: ["hero"], content: "Book fact" }] },
      },
    };
    const [chooser] = await Promise.all([
      page.waitForEvent("filechooser"),
      page.locator('.modal [data-extra-action="import-card"]').click(),
    ]);
    await chooser.setFiles({
      name: "hero.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(importCardJson)),
    });
    await page.waitForFunction(() => {
      const modals = [...document.querySelectorAll(".modal")];
      const top = modals[modals.length - 1];
      return top?.querySelector('[data-field="name"]')?.value === "Imported Hero";
    }, { timeout: 4000 }).catch(() => {});
    const importedFields = await page.evaluate(() => {
      const modals = [...document.querySelectorAll(".modal")];
      const top = modals[modals.length - 1];
      const val = (name) => top?.querySelector(`[data-field="${name}"]`)?.value ?? "";
      return {
        name: val("name"),
        tags: val("tags"),
        description: val("description"),
        personality: val("personality"),
        first_mes: val("first_mes"),
        version: val("version"),
      };
    });
    await page.locator('.modal [data-field="name"]').fill("Imported Hero Edited");
    await page.click(".modal .primary");
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 5000 },
    ).catch(() => {});
    const libAfter = await (await fetch(base + "/api/characters/library")).json();
    const hero = (libAfter.characters || [])
      .find((c) => c.name === "Imported Hero Edited");
    let heroCard = null;
    if (hero) {
      const exp = await (await fetch(base + "/api/characters/export/" + hero.id)).json();
      heroCard = exp.card;
    }
    const importFlowOk = importedFields.name === "Imported Hero"
      && importedFields.tags === "imported, hero"
      && importedFields.description === "Imported description"
      && importedFields.personality === "Calm"
      && importedFields.first_mes === "Hello!"
      && importedFields.version === "1.2"
      && !!heroCard
      && heroCard.data.name === "Imported Hero Edited"
      && heroCard.data.character_book?.entries?.[0]?.content === "Book fact";
    if (!importFlowOk) {
      failed += 1;
      console.log("[FAIL] character editor import flow", { importedFields, heroCard });
    } else {
      console.log("ok   character editor imports JSON, edits fields and keeps hidden lore");
    }
    if (hero) {
      await fetch(base + "/api/characters/library/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: hero.id }),
      });
    }

    // Story chat: unified bubble + in-bubble overlay controls, but no avatars
    // (story and wizard deliberately have no avatar rail).
    const activeIds = (state.characters || []).map((c) => c.id);
    const apiPost = (url, body) => fetch(base + url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    await apiPost("/api/characters/active", { ids: activeIds });
    for (const id of activeIds) {
      await apiPost("/api/characters/avatar/set", {
        id,
        data: tinyPng.toString("base64"),
      });
    }
    await apiPost("/api/config", { mock: true });
    await apiPost("/api/chat", { message: "Тестовая сцена" });
    await apiPost("/api/wizard/chat", { message: "Расскажу про город у моря." });
    await page.reload({ waitUntil: "networkidle" });
    await page.addScriptTag({ content: axeSrc });
    await showView("chat");
    await page.waitForTimeout(450);
    await revealChatHead(page);
    const storyMsgStyle = await page.evaluate(() => {
      const pair = document.querySelector("#messages .story-pair");
      const line = pair?.querySelector(".story-line");
      const toggle = line?.querySelector(".story-toggle");
      const text = line?.querySelector(".story-text");
      const uTools = line?.querySelector(".msg-tools");
      const assistant = pair?.querySelector(".msg.assistant");
      const aBubble = assistant?.querySelector(".bubble");
      const aProse = aBubble?.querySelector(".md");
      const aTools = aBubble?.querySelector(":scope > .msg-tools");
      const userHeader = document.getElementById("btn-user-character");
      const npcHeader = document.getElementById("btn-char-active");
      const userWorld = document.getElementById("btn-user-add");
      const cs = (el, pseudo) => (el ? getComputedStyle(el, pseudo || null) : null);
      const aStyle = cs(aBubble);
      const aProseStyle = cs(aProse);
      const hairline = cs(line, "::after");
      const bubbleBefore = cs(aBubble, "::before");
      return {
        avatarImages: document.querySelectorAll("#messages .msg-avatar img").length,
        roleMedallions: document.querySelectorAll("#messages .msg-avatar, #messages .msg-side").length,
        storyPair: document.querySelectorAll("#messages .story-pair").length,
        lineCollapsed: !!line && !line.classList.contains("expanded")
          && toggle?.getAttribute("aria-expanded") === "false",
        lineText: text?.textContent?.trim() || "",
        lineLabel: /(^|\s)(Вы|Модель)(\s|$)/.test(line?.textContent || ""),
        lineMark: line?.querySelector(".story-mark")?.textContent || "",
        hairline: !!hairline && hairline.content !== "none"
          && hairline.height === "1px" && hairline.backgroundImage !== "none",
        roleNames: document.querySelectorAll("#messages .who, #messages .story-who").length,
        assistantBubble: !!aProse,
        toolsInLine: !!uTools && uTools.parentElement === line,
        toolsInBubble: !!aTools && aTools.parentElement === aBubble,
        overlay: !!uTools && cs(uTools).position === "absolute",
        timeInside: !!uTools?.querySelector(".msg-tools-time")?.textContent?.trim()
          && !!aTools?.querySelector(".msg-tools-time")?.textContent?.trim(),
        assistantBorderless: !!aStyle
          && aStyle.backgroundColor === "rgba(0, 0, 0, 0)"
          && aStyle.borderTopWidth === "0px" && parseFloat(aStyle.paddingLeft) === 0,
        proseFont: !!aProseStyle && /Georgia/i.test(aProseStyle.fontFamily)
          && aProseStyle.fontSize === "16.5px",
        verticalLine: !bubbleBefore || bubbleBefore.content === "none"
          || bubbleBefore.display === "none",
        userHeaderHidden: !!userHeader && userHeader.classList.contains("hidden"),
        npcHeaderVisible: !!npcHeader && !npcHeader.classList.contains("hidden")
          && getComputedStyle(npcHeader).display !== "none",
        worldUserHidden: !!userWorld && userWorld.classList.contains("hidden"),
      };
    });
    await page.click("#messages .story-pair .story-toggle");
    await page.waitForTimeout(70);
    const storyLineExpanded = await page.evaluate(() => {
      const line = document.querySelector("#messages .story-pair .story-line");
      const toggle = line?.querySelector(".story-toggle");
      const text = line?.querySelector(".story-text");
      return {
        expanded: !!line && line.classList.contains("expanded"),
        aria: toggle?.getAttribute("aria-expanded") || "",
        clamp: text ? getComputedStyle(text).webkitLineClamp : "",
        mark: line?.querySelector(".story-mark")?.textContent || "",
      };
    });
    await page.click("#messages .story-pair .story-toggle");
    await page.waitForTimeout(70);
    const storyLineCollapsed = await page.evaluate(() => {
      const line = document.querySelector("#messages .story-pair .story-line");
      return {
        expanded: !!line && line.classList.contains("expanded"),
        aria: line?.querySelector(".story-toggle")?.getAttribute("aria-expanded") || "",
      };
    });
    // Story scene modal exposes place/time like roleplay and saves them.
    await page.click("#btn-char-active");
    await page.waitForSelector(".modal .modal-body", { timeout: 3000 }).catch(() => {});
    const storySceneModal = await page.evaluate(() => ({
      hasLocation: !!document.querySelector('.modal [data-field="location"]'),
      hasTime: !!document.querySelector('.modal [data-field="time"]'),
      cards: document.querySelectorAll(".modal .card-opt").length,
    }));
    await page.fill('.modal [data-field="location"]', "Библиотека");
    await page.fill('.modal [data-field="time"]', "Вечер");
    await page.click(".modal .primary");
    await page.waitForFunction(() => {
      const title = document.getElementById("btn-char-active")?.title || "";
      return title.includes("Библиотека") && title.includes("Вечер");
    }, { timeout: 4000 }).catch(() => {});
    const storySceneSaved = await page.evaluate(async () => {
      const st = await (await fetch("/api/state")).json();
      return {
        location: st.scene?.location || "",
        time: st.scene?.time || "",
        title: document.getElementById("btn-char-active")?.title || "",
      };
    });
    await showView("chat");
    await showView("wizard");
    const wizardMsgStyle = await page.evaluate(() => {
      const msgs = [...document.querySelectorAll("#wiz-chat-msgs .msg")];
      const user = msgs.find((m) => m.classList.contains("user"));
      const assistant = msgs.find((m) => m.classList.contains("assistant"));
      const uTools = user?.querySelector(".bubble > .msg-tools");
      const aTools = assistant?.querySelector(".bubble > .msg-tools");
      return {
        messages: msgs.length,
        avatars: document.querySelectorAll("#wiz-chat-msgs .msg-avatar, #wiz-chat-msgs .avatar-box").length,
        toolsInside: !!uTools && !!aTools
          && uTools.parentElement === user.querySelector(".bubble")
          && aTools.parentElement === assistant.querySelector(".bubble"),
        overlay: !!uTools && getComputedStyle(uTools).position === "absolute",
        timeInside: !!uTools?.querySelector(".msg-tools-time")?.textContent?.trim()
          && !!aTools?.querySelector(".msg-tools-time")?.textContent?.trim(),
      };
    });
    await showView("chat");
    await page.waitForTimeout(260);
    if (storyMsgStyle.avatarImages !== 0 || storyMsgStyle.roleMedallions !== 0
        || storyMsgStyle.storyPair < 1 || !storyMsgStyle.lineCollapsed
        || !storyMsgStyle.lineText || storyMsgStyle.lineLabel
        || storyMsgStyle.lineMark !== "▸" || !storyMsgStyle.hairline
        || storyMsgStyle.roleNames !== 0 || !storyMsgStyle.assistantBubble
        || !storyMsgStyle.toolsInLine || !storyMsgStyle.toolsInBubble
        || !storyMsgStyle.overlay || !storyMsgStyle.timeInside
        || !storyMsgStyle.assistantBorderless || !storyMsgStyle.proseFont
        || !storyMsgStyle.verticalLine || !storyMsgStyle.userHeaderHidden
        || !storyMsgStyle.npcHeaderVisible || !storyMsgStyle.worldUserHidden) {
      failed += 1;
      console.log("[FAIL] story collapsed direction layout", storyMsgStyle);
    } else if (!storyLineExpanded.expanded || storyLineExpanded.aria !== "true"
        || storyLineExpanded.clamp !== "none" || storyLineExpanded.mark !== "▾"
        || storyLineCollapsed.expanded || storyLineCollapsed.aria !== "false") {
      failed += 1;
      console.log("[FAIL] story direction expand/collapse", {
        storyLineExpanded, storyLineCollapsed,
      });
    } else {
      console.log("ok   story chat collapses user text into a hairline header without role labels");
    }
    if (!storySceneModal.hasLocation || !storySceneModal.hasTime
        || storySceneModal.cards < 2
        || storySceneSaved.location !== "Библиотека"
        || storySceneSaved.time !== "Вечер"
        || !storySceneSaved.title.includes("Библиотека")
        || !storySceneSaved.title.includes("Вечер")) {
      failed += 1;
      console.log("[FAIL] story scene location/time panel", {
        storySceneModal, storySceneSaved,
      });
    } else {
      console.log("ok   story scene modal edits location/time and saves them");
    }
    if (wizardMsgStyle.messages < 2 || wizardMsgStyle.avatars !== 0
        || !wizardMsgStyle.toolsInside || !wizardMsgStyle.overlay
        || !wizardMsgStyle.timeInside) {
      failed += 1;
      console.log("[FAIL] wizard messages unified without avatars", wizardMsgStyle);
    } else {
      console.log("ok   wizard chat uses bubbles + in-bubble overlay controls without avatars");
    }
    reportViolations("light/chat-with-avatars", await runAxe());
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "chat-avatars-light.png") });
    }

    // "Update lorebook" stays disabled + busy until the model answers, and
    // cannot fire a second request while the first one is in flight.
    let lorebookHits = 0;
    await page.route("**/api/lorebook/update_from_chat", async (route) => {
      lorebookHits += 1;
      await new Promise((r) => setTimeout(r, 400));
      await route.continue();
    });
    await revealChatHead(page);
    await page.click("#btn-update-lb");
    await page.waitForFunction(
      () => document.getElementById("btn-update-lb")?.classList.contains("is-busy"),
      { timeout: 2000 },
    ).catch(() => {});
    const lbBusy = await page.evaluate(() => {
      const b = document.getElementById("btn-update-lb");
      return {
        disabled: !!b?.disabled,
        busy: b?.getAttribute("aria-busy"),
        pressed: b?.classList.contains("is-busy"),
      };
    });
    await revealChatHead(page);
    await page.click("#btn-update-lb", { force: true }).catch(() => {});
    await page.waitForFunction(() => {
      const b = document.getElementById("btn-update-lb");
      return b && !b.disabled && b.getAttribute("aria-busy") === "false";
    }, { timeout: 5000 }).catch(() => {});
    await page.waitForTimeout(150);
    if (!lbBusy.disabled || lbBusy.busy !== "true" || !lbBusy.pressed
        || lorebookHits !== 1) {
      failed += 1;
      console.log("[FAIL] update lorebook busy state", { lbBusy, lorebookHits });
    } else {
      console.log("ok   update lorebook button locks while waiting");
    }
    await page.unroute("**/api/lorebook/update_from_chat");

    // Auto theme follows the server OS probe even if the browser media query
    // is stale (Cinnamon/Mint): simulate dark -> light on /api/system-theme.
    await page.evaluate(() => localStorage.setItem("cm3-theme", "auto"));
    await page.route("**/api/system-theme", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, theme: "dark" }) }),
    );
    await page.reload({ waitUntil: "networkidle" });
    await page.waitForTimeout(250);
    const autoDark = await page.evaluate(() => document.documentElement.dataset.theme);
    await page.unroute("**/api/system-theme");
    await page.route("**/api/system-theme", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, theme: "light" }) }),
    );
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await page.waitForTimeout(350);
    const autoLight = await page.evaluate(() => document.documentElement.dataset.theme);
    await page.unroute("**/api/system-theme");
    if (autoDark !== "dark" || autoLight !== "light") {
      failed += 1;
      console.log("[FAIL] auto theme follows OS probe", { autoDark, autoLight });
    } else {
      console.log("ok   auto theme follows OS probe (dark → light)");
    }

    // Part 3: roleplay scene panel + segmented actor rendering + explicit
    // "Continue scene" button (mock mode, fast).
    const rpState = await (await apiPost("/api/profile/create", {
      name: "Scene Audit",
      mode: "roleplay",
    })).json();
    const sceneVika = await (await apiPost("/api/characters/import", {
      data: { name: "Вика", description: "Спокойная.", tags: ["npc-audit"] },
    })).json();
    const sceneKolya = await (await apiPost("/api/characters/import", {
      data: { name: "Коля", description: "Настороженный." },
    })).json();
    for (const id of [sceneVika.id, sceneKolya.id]) {
      await apiPost("/api/characters/avatar/set", {
        id,
        data: tinyPng.toString("base64"),
      });
    }
    await apiPost("/api/scene", {
      present: [sceneVika.id, sceneKolya.id],
      location: "Таверна",
      time: "Вечер, спустя час",
    });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(250);
    await revealChatHead(page);
    const sceneChip = await page.evaluate(() => {
      const npcBtn = document.getElementById("btn-char-active");
      const userBtn = document.getElementById("btn-user-character");
      return {
        hidden: document.getElementById("btn-scene-next")?.classList.contains("hidden") ?? true,
        avatarCount: document.querySelectorAll("#cast-npc-slot .cast-avatar").length,
        visibleText: (document.getElementById("cast-npc-slot")?.textContent || "").trim(),
        title: npcBtn?.title || "",
        aria: npcBtn?.getAttribute("aria-label") || "",
        timeInTitle: (npcBtn?.title || "").includes("Вечер"),
        userVisible: !!userBtn && !userBtn.classList.contains("hidden")
          && getComputedStyle(userBtn).display !== "none",
        npcVisible: !!npcBtn && getComputedStyle(npcBtn).display !== "none",
      };
    });
    await page.click("#btn-char-active");
    await page.waitForSelector(".modal .modal-body", { timeout: 3000 }).catch(() => {});
    const sceneModal = await page.evaluate(() => ({
      location: document.querySelector('.modal [data-field="location"]')?.value ?? null,
      time: document.querySelector('.modal [data-field="time"]')?.value ?? null,
      cards: document.querySelectorAll(".modal .card-opt").length,
    }));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(180);
    if (sceneChip.avatarCount !== 2 || sceneChip.visibleText.includes("Вика")
        || !sceneChip.title.includes("Вика") || !sceneChip.title.includes("Коля")
        || !sceneChip.aria.includes("Вика") || !sceneChip.userVisible
        || !sceneChip.npcVisible || sceneModal.location !== "Таверна"
        || sceneModal.time !== "Вечер, спустя час" || sceneModal.cards < 3
        || !sceneChip.timeInTitle || sceneChip.hidden) {
      failed += 1;
      console.log("[FAIL] roleplay scene panel", { sceneChip, sceneModal });
    } else {
      console.log("ok   roleplay header cast is avatar-only (player left, overlapping NPC stack right)");
    }

    // Overflow indicator: 4 scene characters show 3 overlapping avatars + "+1",
    // with no names in visible text (names stay in title/aria only).
    const extraSceneIds = [];
    for (const name of ["Олег", "Мария"]) {
      const r = await (await apiPost("/api/characters/import", {
        data: { name, description: "Второстепенный герой." },
      })).json();
      extraSceneIds.push(r.id);
      await apiPost("/api/characters/avatar/set", {
        id: r.id,
        data: tinyPng.toString("base64"),
      });
    }
    await apiPost("/api/scene", {
      present: [sceneVika.id, sceneKolya.id, ...extraSceneIds],
      location: "Таверна",
    });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForFunction(
      () => document.querySelectorAll("#cast-npc-slot .cast-avatar img").length === 3,
      { timeout: 4000 },
    ).catch(() => {});
    await revealChatHead(page);
    const castOverflow = await page.evaluate(() => {
      const stack = document.getElementById("cast-npc-slot");
      const avatars = [...(stack?.querySelectorAll(".cast-avatar") || [])];
      const rects = avatars.map((a) => a.getBoundingClientRect());
      const userBtn = document.getElementById("btn-user-character");
      const npcBtn = document.getElementById("btn-char-active");
      const ur = userBtn?.getBoundingClientRect();
      const nr = npcBtn?.getBoundingClientRect();
      return {
        avatars: avatars.length,
        imgs: stack?.querySelectorAll(".cast-avatar img").length || 0,
        more: stack?.querySelector(".cast-more")?.textContent || "",
        overlap: rects.length >= 2 && rects[1].left < rects[0].right - 2,
        visibleText: (stack?.textContent || "").trim(),
        title: npcBtn?.title || "",
        aria: npcBtn?.getAttribute("aria-label") || "",
        userLeftOfNpc: !!(ur && nr) && ur.right <= nr.left + 1,
      };
    });
    if (castOverflow.avatars !== 3 || castOverflow.imgs !== 3
        || castOverflow.more !== "+1" || !castOverflow.overlap
        || castOverflow.visibleText.includes("Вика")
        || castOverflow.visibleText.includes("Мария")
        || !castOverflow.title.includes("Мария") || !castOverflow.aria.includes("Олег")
        || !castOverflow.userLeftOfNpc) {
      failed += 1;
      console.log("[FAIL] header cast overflow stack", castOverflow);
    } else {
      console.log("ok   header cast shows 3 overlapping NPC avatars + '+1' with names only in tooltip");
    }
    await apiPost("/api/scene", {
      present: [sceneVika.id, sceneKolya.id],
      location: "Таверна",
    });
    for (const id of extraSceneIds) {
      await apiPost("/api/characters/library/delete", { id });
    }
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(220);
    await apiPost("/api/chat", { message: "Коля зашёл и сказал Вике: привет" });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForSelector(".msg.segmented .segment-row", { timeout: 4000 })
      .catch(() => {});
    await page.waitForTimeout(350);
    const segmented = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.segmented");
      const rows = [...document.querySelectorAll(".msg.segmented .segment-row")];
      return {
        rows: rows.length,
        names: rows.map((r) => r.querySelector(".who")?.textContent || ""),
        avatars: rows.filter((r) => !!r.querySelector(".msg-avatar")).length,
        bubbleTools: rows.map((r) => r.querySelectorAll(".bubble > .msg-tools").length),
        footerTools: wrap
          ? wrap.querySelectorAll(".segment-row ~ .msg-footer .msg-tools").length
          : 0,
        triggers: document.querySelectorAll(".msg-actions-trigger").length,
        continueVisible: !document.getElementById("btn-scene-next")?.classList.contains("hidden"),
        continueEnabled: !document.getElementById("btn-scene-next")?.disabled,
      };
    });
    if (segmented.rows < 2 || !segmented.names.some((n) => n.includes("Вика"))
        || !segmented.names.some((n) => n.includes("Коля"))
        || segmented.avatars < 2 || segmented.bubbleTools.slice(-1)[0] !== 1
        || segmented.bubbleTools.slice(0, -1).some((n) => n !== 0)
        || segmented.footerTools !== 0 || segmented.triggers !== 0
        || !segmented.continueVisible || !segmented.continueEnabled) {
      failed += 1;
      console.log("[FAIL] segmented actor messages / continue scene", segmented);
    } else {
      console.log("ok   segmented actor replies: avatars per speaker, toolbar inside last bubble");
    }

    // Roleplay «Scenario» layout: the avatar medallion leads the turn header
    // beside the small-caps name; NPC turns are borderless prose indented to
    // the name column, the player's line is a compact right-side slip. Turns
    // are separated by a hairline with a diamond.
    const rpLayout = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.segmented");
      const row = wrap?.querySelector(".segment-row");
      const avatarBtn = row?.querySelector(".msg-avatar-btn");
      const avatar = row?.querySelector(".msg-avatar");
      const who = row?.querySelector(".who");
      const contentEl = row?.querySelector(".md");
      const side = row?.querySelector(".msg-side");
      const bubble = row?.querySelector(".bubble");
      const urow = document.querySelector(".msg.user .msg-row");
      const uAvatar = urow?.querySelector(".msg-avatar");
      const uWho = urow?.querySelector(".who");
      const uSide = urow?.querySelector(".msg-side");
      const uBubble = urow?.querySelector(".bubble");
      const uContent = urow?.querySelector(".plain");
      const r = (x) => x ? x.getBoundingClientRect() : null;
      const ar = r(avatar), wr = r(who), br = r(bubble);
      const uar = r(uAvatar), ubr = r(uBubble), uwr = r(uWho);
      const bubbles = [...document.querySelectorAll("#messages .msg .bubble")]
        .map((b) => b.getBoundingClientRect());
      const npcWrap = r(wrap);
      const userMsg = document.querySelector("#messages .msg.user");
      const userWrap = r(userMsg);
      const leftGutter = userWrap && ubr ? Math.round(ubr.left - userWrap.left) : 0;
      const npcProse = contentEl ? getComputedStyle(contentEl) : null;
      const userProse = uContent ? getComputedStyle(uContent) : null;
      const sideStyle = side ? getComputedStyle(side) : null;
      const npcBubbleStyle = bubble ? getComputedStyle(bubble) : null;
      const userBubbleStyle = uBubble ? getComputedStyle(uBubble) : null;
      const wrapStyle = wrap ? getComputedStyle(wrap) : null;
      const turnBefore = wrap ? getComputedStyle(wrap, "::before") : null;
      const turnAfter = wrap ? getComputedStyle(wrap, "::after") : null;
      const npcLine = bubble ? getComputedStyle(bubble, "::before") : null;
      const userLine = uBubble ? getComputedStyle(uBubble, "::before") : null;
      const headActions = document.getElementById("chat-head-actions");
      const headActionsStyle = headActions ? getComputedStyle(headActions) : null;
      const centeredRow = (a, n) => !!a && !!n
        && Math.abs((a.top + a.bottom) / 2 - (n.top + n.bottom) / 2) <= 2.5;
      const infoTime = wrap?.querySelector(".msg-tools-time")?.textContent || "";
      const infoEdit = wrap?.querySelector(".msg-tools-edit")?.textContent || "";
      return {
        avatarBtn: !!avatarBtn,
        aria: avatarBtn?.getAttribute("aria-label") || "",
        avatarWidth: ar ? Math.round(ar.width) : 0,
        avatarRadius: avatar ? getComputedStyle(avatar).borderRadius : "",
        avatarInsideBubble: !!avatar && !!bubble && bubble.contains(avatar),
        userAvatarInsideBubble: !!uAvatar && !!uBubble && uBubble.contains(uAvatar),
        nameBesideAvatar: !!ar && !!wr && wr.left >= ar.right + 6 && centeredRow(ar, wr),
        userNameBesideAvatar: !!uar && !!uwr && uwr.right <= uar.left - 6
          && centeredRow(uar, uwr),
        userAvatarAtRight: !!uar && !!ubr && ubr.right - uar.right >= 10
          && ubr.right - uar.right <= 26,
        sideDisplay: sideStyle?.display || "",
        sideDirection: sideStyle?.flexDirection || "",
        sideFloat: sideStyle?.float || "",
        userSideFloat: uSide ? getComputedStyle(uSide).float : "",
        nameFont: who ? getComputedStyle(who).fontFamily : "",
        nameTransform: who ? getComputedStyle(who).textTransform : "",
        nameSpacing: who ? parseFloat(getComputedStyle(who).letterSpacing) || 0 : 0,
        messageFont: contentEl ? getComputedStyle(contentEl).fontFamily : "",
        proseIndent: npcProse ? parseFloat(npcProse.paddingLeft) : 0,
        nameOffset: br && wr ? Math.round(wr.left - br.left) : 0,
        userProseIndent: userProse ? parseFloat(userProse.paddingLeft) : 0,
        userProseIndentRight: userProse ? parseFloat(userProse.paddingRight) : 0,
        npcBubbleTransparent: !!npcBubbleStyle
          && npcBubbleStyle.backgroundColor === "rgba(0, 0, 0, 0)"
          && parseFloat(npcBubbleStyle.paddingLeft) === 0,
        npcBubbleRadius: npcBubbleStyle?.borderRadius || "",
        sameSurface: !!userBubbleStyle && !!headActionsStyle
          && userBubbleStyle.backgroundColor === headActionsStyle.backgroundColor
          && userBubbleStyle.borderTopColor === headActionsStyle.borderTopColor
          && userBubbleStyle.borderTopWidth === headActionsStyle.borderTopWidth
          && userBubbleStyle.borderRadius === headActionsStyle.borderRadius,
        userBorderRight: userBubbleStyle?.borderRightWidth || "",
        userBorderTop: userBubbleStyle?.borderTopWidth || "",
        userBorderLeft: userBubbleStyle?.borderLeftWidth || "",
        userRadius: userBubbleStyle?.borderRadius || "",
        userBubbleWidth: ubr ? Math.round(ubr.width) : 0,
        lineShown: !!npcLine && npcLine.content !== "none"
          && npcLine.width === "1px" && npcLine.position === "absolute"
          && Math.abs(parseFloat(npcLine.left) - 21.5) <= 1
          && parseFloat(npcLine.height) > 20,
        userLineShown: !!userLine && userLine.content !== "none"
          && userLine.width === "1px" && userLine.position === "absolute"
          && Math.abs(parseFloat(userLine.right) - 35.5) <= 1
          && parseFloat(userLine.height) > 20,
        userTurnWidth: userWrap ? Math.round(userWrap.width) : 0,
        npcAtLeft: !!br && !!npcWrap && Math.abs(br.left - npcWrap.left) <= 1,
        userAtRight: !!ubr && !!userWrap && Math.abs(userWrap.right - ubr.right) <= 1,
        leftGutter,
        separated: bubbles.length > 2 && !!br && !!ubr && !!npcWrap && !!userWrap,
        turnMargin: wrapStyle ? parseFloat(wrapStyle.marginTop) || 0 : 0,
        turnPadding: wrapStyle ? parseFloat(wrapStyle.paddingTop) || 0 : 0,
        dividerNone: !!turnBefore && !!turnAfter
          && turnBefore.content === "none" && turnAfter.content === "none",
        sameTextFamily: !!npcProse && !!userProse
          && npcProse.fontFamily === userProse.fontFamily,
        npcSize: npcProse?.fontSize || "",
        userSize: userProse?.fontSize || "",
        npcFont: npcProse ? `${npcProse.fontFamily} ${npcProse.fontSize}` : "",
        userFont: userProse ? `${userProse.fontFamily} ${userProse.fontSize}` : "",
        bubbles: bubbles.length,
        imgReady: !!row?.querySelector(".msg-avatar img"),
        infoTime: infoTime.trim().length > 0,
        infoEditAbsent: !infoEdit,
      };
    });
    // Director beat: a centred borderless stage remark with hairline ornaments
    // flanking the small-caps label, italic muted serif prose, no avatar or
    // rail. Mock mode skips director beats, so probe the real classes against
    // a rendered speaker row.
    const directorLook = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.segmented");
      const speaker = wrap?.querySelector(".segment-row:not(.director)");
      if (!wrap || !speaker) return null;
      const probe = document.createElement("div");
      probe.className = "msg assistant segmented";
      probe.innerHTML =
        '<div class="msg-row segment-row director"><div class="bubble">' +
        '<div class="director-label">Режиссёр</div>' +
        '<div class="md"><p>Тишина в зале.</p></div></div></div>';
      document.getElementById("messages").appendChild(probe);
      const drow = probe.querySelector(".segment-row.director");
      const dbf = drow.querySelector(".bubble");
      const dmd = drow.querySelector(".md");
      const label = drow.querySelector(".director-label");
      const smd = speaker.querySelector(".md");
      const swho = speaker.querySelector(".who");
      const cs = (el) => getComputedStyle(el);
      const before = getComputedStyle(label, "::before");
      const out = {
        noAvatar: !probe.querySelector(".msg-avatar, .msg-avatar-btn, .msg-side"),
        transparent: cs(dbf).backgroundColor === "rgba(0, 0, 0, 0)",
        noBorder: cs(dbf).borderTopWidth === "0px"
          && cs(dbf).boxShadow === "none"
          && parseFloat(cs(dbf).paddingLeft) === 0,
        noLine: getComputedStyle(dbf, "::before").content === "none",
        centered: cs(dbf).textAlign === "center"
          && Math.abs(parseFloat(cs(dbf).marginLeft) - parseFloat(cs(dbf).marginRight)) <= 1,
        sameProseFamily: cs(dmd).fontFamily === cs(smd).fontFamily,
        italicMuted: cs(dmd).fontStyle === "italic" && cs(dmd).fontSize === "14.5px",
        labelNameFont: !!swho && cs(label).fontFamily === cs(swho).fontFamily,
        labelAccent: !!swho && cs(label).color === cs(swho).color,
        labelUppercase: cs(label).textTransform === "uppercase",
        labelSpacing: (parseFloat(cs(label).letterSpacing) || 0) >= 1.5,
        labelLines: before.content !== "none" && before.width === "26px"
          && before.height === "1px",
      };
      probe.remove();
      return out;
    });
    if (
      !directorLook ||
      !directorLook.noAvatar ||
      !directorLook.transparent ||
      !directorLook.noBorder ||
      !directorLook.noLine ||
      !directorLook.centered ||
      !directorLook.sameProseFamily ||
      !directorLook.italicMuted ||
      !directorLook.labelNameFont ||
      !directorLook.labelAccent ||
      !directorLook.labelUppercase ||
      !directorLook.labelSpacing ||
      !directorLook.labelLines
    ) {
      failed += 1;
      console.log("[FAIL] director remark style", directorLook);
    } else {
      console.log("ok   director beat is a centred borderless remark with hairline label ornaments");
    }
    if (!rpLayout.avatarBtn || !rpLayout.aria || !rpLayout.imgReady
        || rpLayout.avatarWidth !== 44 || rpLayout.avatarRadius !== "13px"
        || !rpLayout.avatarInsideBubble || !rpLayout.userAvatarInsideBubble
        || !rpLayout.nameBesideAvatar || !rpLayout.userNameBesideAvatar
        || !rpLayout.userAvatarAtRight
        || rpLayout.sideDisplay !== "flex" || rpLayout.sideDirection !== "row"
        || rpLayout.sideFloat !== "none" || rpLayout.userSideFloat !== "none"
        || !/Trebuchet/i.test(rpLayout.nameFont)
        || rpLayout.nameFont === rpLayout.messageFont
        || rpLayout.nameTransform !== "uppercase" || rpLayout.nameSpacing < 1
        || Math.abs(rpLayout.proseIndent - 54) > 1.5
        || Math.abs(rpLayout.nameOffset - 54) > 1.5
        || rpLayout.userProseIndent !== 0
        || Math.abs(rpLayout.userProseIndentRight - 54) > 1.5
        || !rpLayout.npcBubbleTransparent || rpLayout.npcBubbleRadius !== "0px"
        || !rpLayout.lineShown || !rpLayout.userLineShown
        || !rpLayout.sameSurface
        || rpLayout.userBorderRight !== "1px" || rpLayout.userBorderTop !== "1px"
        || rpLayout.userBorderLeft !== "1px" || rpLayout.userRadius !== "12px"
        || rpLayout.userBubbleWidth > rpLayout.userTurnWidth
        || !rpLayout.npcAtLeft || !rpLayout.userAtRight || rpLayout.leftGutter < 40
        || !rpLayout.separated
        || rpLayout.turnMargin < 24 || rpLayout.turnPadding > 1
        || !rpLayout.dividerNone
        || !rpLayout.sameTextFamily
        || rpLayout.npcSize !== "16.5px" || rpLayout.userSize !== "16.5px"
        || !rpLayout.infoTime || !rpLayout.infoEditAbsent) {
      failed += 1;
      console.log("[FAIL] roleplay scenario layout", rpLayout);
    } else {
      console.log("ok   roleplay: mirrored player line, avatar lines both sides, no turn divider");
    }
    const avatarSizes = [];
    for (const vw of [1440, 900, 420]) {
      await page.setViewportSize({ width: vw, height: 900 });
      await page.waitForTimeout(150);
      avatarSizes.push(await page.evaluate(() => Math.round(
        document.querySelector(".msg.segmented .segment-row .msg-avatar").getBoundingClientRect().width)));
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.waitForTimeout(150);
    if (!avatarSizes.every((s) => s === 44)) {
      failed += 1;
      console.log("[FAIL] avatar size stays 44px", avatarSizes);
    } else {
      console.log(`ok   avatar stays 44px at 1440/900/420 (${avatarSizes.join(", ")} px)`);
    }
    await page.mouse.move(2, 2);
    await page.waitForTimeout(220);
    const toolsHidden = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.segmented");
      const t = wrap?.querySelector(".msg-tools");
      const cs = t ? getComputedStyle(t) : null;
      return {
        opacity: cs?.opacity,
        pointer: cs?.pointerEvents,
        hasInfo: !!t?.querySelector(".msg-tools-info"),
        timeText: t?.querySelector(".msg-tools-time")?.textContent || "",
      };
    });
    await page.locator(".msg.segmented .segment-row").last().hover();
    await page.waitForTimeout(320);
    const toolsShown = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.segmented");
      const t = wrap?.querySelector(".msg-tools");
      const rows = wrap ? [...wrap.querySelectorAll(".segment-row")] : [];
      const lastRow = rows[rows.length - 1];
      const bubble = lastRow?.querySelector(".bubble");
      const tr = t?.getBoundingClientRect();
      const br = bubble?.getBoundingClientRect();
      const info = t?.querySelector(".msg-tools-info");
      const cs = t ? getComputedStyle(t) : null;
      return {
        opacity: cs?.opacity,
        pointer: cs?.pointerEvents,
        position: cs?.position,
        insideBubble: !!t && t.parentElement === bubble,
        inBottomRight: !!(tr && br)
          && tr.right <= br.right + 1 && br.right - tr.right <= 14
          && tr.bottom <= br.bottom + 1 && br.bottom - tr.bottom <= 14
          && tr.top >= br.top - 1 && tr.left >= br.left - 1,
        overlaysText: !!(tr && br) && tr.top < br.bottom && tr.left < br.right,
        infoInside: !!info && info.parentElement === t,
        infoTime: (t?.querySelector(".msg-tools-time")?.textContent || "").trim(),
        infoEditAbsent: !t?.querySelector(".msg-tools-edit"),
      };
    });
    if (toolsHidden.opacity !== "0" || toolsHidden.pointer !== "none"
        || !toolsHidden.hasInfo || !toolsHidden.timeText.trim()
        || toolsShown.opacity !== "1" || toolsShown.position !== "absolute"
        || !toolsShown.insideBubble || !toolsShown.inBottomRight
        || !toolsShown.overlaysText || !toolsShown.infoInside
        || !toolsShown.infoTime || !toolsShown.infoEditAbsent) {
      failed += 1;
      console.log("[FAIL] desktop message tools/time hover overlay", { toolsHidden, toolsShown });
    } else {
      console.log("ok   desktop controls overlay bubble bottom-right with time inside");
    }
    await page.mouse.move(2, 2);
    await page.waitForTimeout(220);
    await page.locator(".msg.user .bubble").first().hover();
    await page.waitForTimeout(300);
    const userTime = await page.evaluate(() => {
      const wrap = document.querySelector(".msg.user");
      const t = wrap?.querySelector(".msg-tools");
      const time = t?.querySelector(".msg-tools-time");
      const bubble = wrap?.querySelector(".bubble");
      const tr = t?.getBoundingClientRect();
      const br = bubble?.getBoundingClientRect();
      return {
        opacity: t ? getComputedStyle(t).opacity : "",
        insideBubble: !!t && t.parentElement === bubble,
        bottomRight: !!(tr && br)
          && tr.right <= br.right + 1 && tr.bottom <= br.bottom + 1,
        timeText: (time?.textContent || "").trim(),
        visible: time ? time.offsetHeight > 0 : false,
      };
    });
    if (userTime.opacity !== "1" || !userTime.insideBubble || !userTime.bottomRight
        || !userTime.timeText || !userTime.visible) {
      failed += 1;
      console.log("[FAIL] user message time in hover toolbar", userTime);
    } else {
      console.log("ok   user time shows inside the disappearing toolbar");
    }
    await page.mouse.move(2, 2);
    await page.locator(".msg.segmented .msg-avatar-btn").first().click();
    await page.waitForSelector(".avatar-lightbox", { timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(220);
    const lightbox = await page.evaluate(() => {
      const m = document.querySelector(".avatar-lightbox");
      const img = m?.querySelector(".avatar-lightbox-img");
      const frame = m?.querySelector(".avatar-lightbox-frame")?.getBoundingClientRect();
      return {
        open: !!m,
        role: m?.getAttribute("role"),
        modal: m?.getAttribute("aria-modal"),
        labelled: !!document.getElementById(m?.getAttribute("aria-labelledby") || ""),
        title: m?.querySelector(".avatar-lightbox-title")?.textContent || "",
        img: !!img && img.complete && img.naturalWidth > 0,
        bigger: frame ? frame.width >= 260 : false,
        close: Math.min(
          m?.querySelector(".avatar-lightbox-close")?.getBoundingClientRect().width || 0,
          m?.querySelector(".avatar-lightbox-close")?.getBoundingClientRect().height || 0,
        ),
      };
    });
    if (!lightbox.open || lightbox.role !== "dialog" || lightbox.modal !== "true"
        || !lightbox.labelled || !lightbox.title || !lightbox.img
        || !lightbox.bigger || lightbox.close < 44) {
      failed += 1;
      console.log("[FAIL] avatar lightbox", lightbox);
    } else {
      console.log("ok   clickable avatar opens enlarged lightbox");
    }
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "avatar-lightbox.png") });
    }
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.querySelector(".avatar-lightbox"),
      { timeout: 3000 }).catch(() => {});
    const lightboxFocus = await page.evaluate(() => ({
      closed: !document.querySelector(".avatar-lightbox"),
      focused: document.activeElement?.classList.contains("msg-avatar-btn") || false,
    }));
    if (!lightboxFocus.closed || !lightboxFocus.focused) {
      failed += 1;
      console.log("[FAIL] avatar lightbox Escape/focus", lightboxFocus);
    } else {
      console.log("ok   avatar lightbox closes on Escape and restores focus");
    }
    await revealChatHead(page);
    await page.click("#btn-scene-next");
    await page.waitForFunction(async () => {
      const st = await (await fetch("/api/state")).json();
      return (st.history || []).length >= 3;
    }, { timeout: 6000 }).catch(() => {});
    await page.waitForFunction(() => {
      const msgs = document.querySelectorAll(".msg.segmented");
      return msgs.length >= 2;
    }, { timeout: 5000 }).catch(() => {});
    const continueResult = await page.evaluate(async () => {
      const st = await (await fetch("/api/state")).json();
      return {
        history: (st.history || []).length,
        segmentedMsgs: document.querySelectorAll(".msg.segmented").length,
      };
    });
    if (continueResult.history < 3 || continueResult.segmentedMsgs < 2) {
      failed += 1;
      console.log("[FAIL] Continue scene action", continueResult);
    } else {
      console.log("ok   Continue scene adds one explicit actor beat");
    }
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "scene-segments-light.png") });
    }
    // Continue scene now varies the speaker(s) at random; create a guaranteed
    // two-speaker reply for the multi-hero edit attribution check below.
    await apiPost("/api/chat", { message: "Вика и Коля продолжают разговор" });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(300);

    // Edit attribution + multi-character legacy reply: editing the last
    // assistant turn keeps both character_ids, clears segments, records who
    // edited it, and renders BOTH hero avatars full-size with their names
    // (no tiny unnamed stack); time + "edited: <name>" live in the toolbar.
    // The player's hero is a normal library card selected via Пользователь.
    const heroImport = await (await apiPost("/api/characters/import", {
      data: { name: "Александр", description: "Отважный герой.", tags: ["hero-audit"] },
    })).json();
    const heroCardId = heroImport.id;
    await apiPost("/api/characters/avatar/set", {
      id: heroCardId,
      data: tinyPng.toString("base64"),
    });
    await showView("lorebook");
    const worldPlayerUi = await page.evaluate(() => {
      const btn = document.getElementById("btn-user-add");
      return {
        visible: !!btn && !btn.classList.contains("hidden")
          && getComputedStyle(btn).display !== "none",
        label: (btn?.textContent || "").trim(),
      };
    });
    await page.click("#btn-user-add");
    await page.waitForSelector(".modal .card-opt", { timeout: 3000 }).catch(() => {});
    const playerPickerUi = await page.evaluate((id) => {
      const box = document.querySelector(".modal .card-opts");
      const cards = [...document.querySelectorAll(".modal .card-opt")];
      const style = box ? getComputedStyle(box) : null;
      return {
        hasHero: !!document.querySelector(`.modal .card-opt[data-value="${id}"]`),
        hasNone: !!document.querySelector('.modal .card-opt[data-value="__none__"]'),
        display: style?.display || "",
        grid: style?.gridTemplateColumns || "",
        minCardWidth: cards.length
          ? Math.round(Math.min(...cards.map((c) => c.getBoundingClientRect().width)))
          : 0,
      };
    }, heroCardId);
    await page.click(`.modal .card-opt[data-value="${heroCardId}"]`);
    await page.click(".modal .primary");
    await page.waitForFunction(
      () => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 4000 },
    ).catch(() => {});
    await page.waitForTimeout(200);
    const playerSelected = await page.evaluate(async () => {
      const st = await (await fetch("/api/state")).json();
      const pid = st.player_character?.id || "";
      return {
        id: pid,
        inNpc: (st.characters || []).some((c) => c.id === pid),
        inScene: (st.scene?.present || []).includes(pid),
      };
    });
    const worldPlayerCard = await page.evaluate(() => {
      const hero = [...document.querySelectorAll("#lb-list .card")].find(
        (c) => c.querySelector(".card-title")?.textContent === "Александр",
      );
      return {
        present: !!hero,
        isPlayer: !!hero?.classList.contains("is-player"),
        badge: (hero?.querySelector(".card-kind")?.textContent || "").trim(),
      };
    });
    if (!worldPlayerUi.visible || !playerPickerUi.hasHero || !playerPickerUi.hasNone
        || playerPickerUi.display !== "grid" || !playerPickerUi.grid
        || playerPickerUi.minCardWidth < 150
        || playerSelected.id !== heroCardId || playerSelected.inNpc || playerSelected.inScene) {
      failed += 1;
      console.log("[FAIL] World Пользователь picker / hero selection", {
        worldPlayerUi, playerPickerUi, playerSelected, heroCardId,
      });
    } else {
      console.log("ok   World Пользователь picker uses the same wrapping card grid as NPC picker");
    }
    if (!worldPlayerCard.present || !worldPlayerCard.isPlayer || !worldPlayerCard.badge) {
      failed += 1;
      console.log("[FAIL] selected player card visible in World list", worldPlayerCard);
    } else {
      console.log("ok   selected player hero stays visible in World list with the Player badge");
    }

    // Tag chips filter character cards too (not only lore entries).
    const clickWorldTag = async (label) => {
      await page.evaluate((tag) => {
        const chip = [...document.querySelectorAll("#lb-tags .tag")].find(
          (b) => (b.textContent || "").trim() === tag,
        );
        if (chip) chip.click();
      }, label);
      await page.waitForTimeout(220);
    };
    await clickWorldTag("hero-audit");
    const heroTagFilter = await page.evaluate(() => ({
      titles: [...document.querySelectorAll("#lb-list .card .card-title")].map((n) =>
        (n.textContent || "").trim(),
      ),
    }));
    await clickWorldTag("hero-audit");
    await clickWorldTag("npc-audit");
    const npcTagFilter = await page.evaluate(() => ({
      titles: [...document.querySelectorAll("#lb-list .card .card-title")].map((n) =>
        (n.textContent || "").trim(),
      ),
      heroPresent: !!document.querySelector("#lb-list .card.is-player"),
    }));
    if (!heroTagFilter.titles.includes("Александр")
        || heroTagFilter.titles.includes("Вика")
        || heroTagFilter.titles.includes("Коля")
        || !npcTagFilter.titles.includes("Вика")
        || npcTagFilter.heroPresent) {
      failed += 1;
      console.log("[FAIL] World tag filter for characters", { heroTagFilter, npcTagFilter });
    } else {
      console.log("ok   World tag chips filter both lore entries and character cards");
    }
    await apiPost("/api/chat", {
      message: "Вика и Коля продолжают разговор с Александром",
    });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(260);
    const beforeEdit = await page.evaluate(async () => {
      const d = await (await fetch("/api/state")).json();
      return d.history[d.history.length - 1];
    });
    const longEdited = Array(4).fill(beforeEdit.content).join("\n\n");
    await apiPost("/api/history/edit", { id: beforeEdit.id, text: longEdited });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(350);
    await page.locator("#messages .msg").last().hover();
    await page.waitForTimeout(320);
    const editedInfo = await page.evaluate(() => {
      const msg = document.querySelector("#messages .msg:last-child");
      const bubble = msg?.querySelector(".bubble");
      const side = msg?.querySelector(".msg-side");
      const content = msg?.querySelector(".md");
      const people = [...(msg?.querySelectorAll(".msg-side-person") || [])];
      const userMsgs = [...document.querySelectorAll("#messages .msg.user")];
      const userAvatar = userMsgs[userMsgs.length - 1]?.querySelector(".msg-avatar");
      const firstAvatar = people[0]?.querySelector(".msg-avatar");
      const userHeader = document.getElementById("btn-user-character");
      const headerImg = userHeader?.querySelector(".cast-avatar img");
      const tools = msg?.querySelector(".msg-tools");
      const sr = side?.getBoundingClientRect();
      const cr = content?.getBoundingClientRect();
      return {
        names: people.map((p) => p.querySelector(".who")?.textContent || ""),
        labels: people.every((p) => !!p.querySelector(".who")?.textContent?.trim()),
        sameSize: !!(userAvatar && firstAvatar) && !!userAvatar.querySelector("img")
          && Math.round(userAvatar.getBoundingClientRect().width)
            === Math.round(firstAvatar.getBoundingClientRect().width),
        headerHeroImg: !!headerImg && headerImg.complete && headerImg.naturalWidth > 0,
        headerHeroText: (userHeader?.textContent || "").trim(),
        headerHeroLabel: `${userHeader?.title || ""} ${userHeader?.getAttribute("aria-label") || ""}`,
        avatars: people.filter((p) => !!p.querySelector(".msg-avatar img")).length,
        insideBubble: !!side && !!bubble && bubble.contains(side),
        headerAboveProse: !!(sr && cr) && cr.top >= sr.bottom - 1,
        proseIndent: content ? parseFloat(getComputedStyle(content).paddingLeft) : 0,
        bubbleTransparent: !!bubble
          && getComputedStyle(bubble).backgroundColor === "rgba(0, 0, 0, 0)",
        headerDebug: {
          sideH: sr ? Math.round(sr.height) : 0,
          sideBottom: sr ? Math.round(sr.bottom) : 0,
          contentTop: cr ? Math.round(cr.top) : 0,
        },
        time: (tools?.querySelector(".msg-tools-time")?.textContent || "").trim(),
        edit: (tools?.querySelector(".msg-tools-edit")?.textContent || "").trim(),
        opacity: tools ? getComputedStyle(tools).opacity : "",
        fontSize: (() => {
          const btn = tools?.querySelector("button");
          return btn ? getComputedStyle(btn).fontSize : "";
        })(),
      };
    });
    if (editedInfo.names.length < 2 || !editedInfo.labels
        || !editedInfo.names.includes("Вика") || !editedInfo.names.includes("Коля")
        || !editedInfo.sameSize || editedInfo.avatars < 2
        || !editedInfo.headerHeroImg || editedInfo.headerHeroText.includes("Александр")
        || !editedInfo.headerHeroLabel.includes("Александр")
        || !editedInfo.insideBubble || !editedInfo.headerAboveProse
        || Math.abs(editedInfo.proseIndent - 54) > 1.5
        || !editedInfo.bubbleTransparent
        || !editedInfo.time || !editedInfo.edit.includes("Александр")
        || editedInfo.opacity !== "1" || editedInfo.fontSize !== "10.5px") {
      failed += 1;
      console.log("[FAIL] edited attribution / header medallions above indented prose", editedInfo);
    } else {
      console.log("ok   long message keeps medallion header above indented prose; time/edit info + 20% smaller toolbar buttons");
    }
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "edited-toolbar-light.png") });
    }

    // Very long single-word name in the turn header wraps/breaks inside the
    // header (never pushed out of the slip); multi-word names wrap within
    // the 42ch name measure.
    await apiPost("/api/characters/update", {
      id: heroCardId,
      fields: { name: "ОченьДлинноеИмяПользователяБезПробелов" },
    });
    await apiPost("/api/chat", { message: "Проверка длинного имени" });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(350);
    const longName = await page.evaluate(() => {
      const userMsgs = [...document.querySelectorAll("#messages .msg.user")];
      const last = userMsgs[userMsgs.length - 1];
      const who = last?.querySelector(".msg-side .who");
      const avatar = last?.querySelector(".msg-avatar");
      const slip = last?.querySelector(".bubble");
      if (!who || !avatar || !slip) return null;
      const wr = who.getBoundingClientRect();
      const ar = avatar.getBoundingClientRect();
      const sr = slip.getBoundingClientRect();
      return {
        text: who.textContent || "",
        fontSize: parseFloat(getComputedStyle(who).fontSize),
        fits: who.scrollWidth <= who.clientWidth + 1,
        insideSlip: wr.left >= sr.left - 1 && wr.right <= sr.right + 1,
        besideAvatar: wr.right <= ar.left + 1,
        overflow: document.documentElement.scrollWidth
          > document.documentElement.clientWidth + 1,
      };
    });
    if (!longName || longName.fontSize > 11.5 || !longName.fits
        || !longName.insideSlip || !longName.besideAvatar || longName.overflow) {
      failed += 1;
      console.log("[FAIL] long single-word name stays inside header", longName);
    } else {
      console.log(`ok   long name stays inside the header beside the avatar (${longName.fontSize}px)`);
    }
    await apiPost("/api/characters/update", {
      id: heroCardId,
      fields: { name: "Александр Великий Путешественник и Хранитель Тысячи Звёздных Дорог" },
    });
    await apiPost("/api/chat", { message: "Проверка имени с пробелами" });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(350);
    const wrappedName = await page.evaluate(() => {
      const userMsgs = [...document.querySelectorAll("#messages .msg.user")];
      const last = userMsgs[userMsgs.length - 1];
      const who = last?.querySelector(".msg-side .who");
      const slip = last?.querySelector(".bubble");
      if (!who || !slip) return null;
      const cs = getComputedStyle(who);
      const wr = who.getBoundingClientRect();
      const sr = slip.getBoundingClientRect();
      return {
        height: Math.round(wr.height),
        line: Math.round(parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.25),
        fits: who.scrollWidth <= who.clientWidth + 1,
        insideSlip: wr.left >= sr.left - 1 && wr.right <= sr.right + 1,
        maxWidth: cs.maxWidth,
      };
    });
    if (!wrappedName || !wrappedName.fits || wrappedName.height < wrappedName.line * 1.6
        || !wrappedName.insideSlip || wrappedName.maxWidth === "none") {
      failed += 1;
      console.log("[FAIL] multi-word name wraps inside the header", wrappedName);
    } else {
      console.log("ok   multi-word name wraps within the 42ch header measure");
    }
    await apiPost("/api/characters/update", {
      id: heroCardId,
      fields: { name: "Александр" },
    });

    // Switching the player hero mid-story: old user turns keep their frozen
    // hero name/avatar; new turns belong to the new hero (also in state).
    const borisImport = await (await apiPost("/api/characters/import", {
      data: { name: "Борис", description: "Второй герой." },
    })).json();
    const borisId = borisImport.id;
    await apiPost("/api/characters/avatar/set", {
      id: borisId,
      data: tinyPng.toString("base64"),
    });
    await apiPost("/api/characters/player", { id: borisId });
    await apiPost("/api/chat", { message: "Борис спрашивает Вику и Колю: где мы?" });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForFunction(
      () => [...document.querySelectorAll("#messages .msg.user .msg-avatar img")].length >= 2,
      { timeout: 4000 },
    ).catch(() => {});
    const heroSwitch = await page.evaluate(async () => {
      const st = await (await fetch("/api/state")).json();
      const users = (st.history || []).filter((m) => m.role === "user");
      const alexTurn = users.find((m) =>
        String(m.content || "").includes("продолжают разговор с Александром"),
      );
      const userMsgs = [...document.querySelectorAll("#messages .msg.user")];
      const names = userMsgs.map((m) =>
        (m.querySelector(".msg-side .who")?.textContent || "").trim(),
      );
      const alex = userMsgs.find((m) =>
        (m.querySelector(".msg-side .who")?.textContent || "").includes("Александр"),
      );
      const boris = userMsgs.find((m) =>
        (m.querySelector(".msg-side .who")?.textContent || "").includes("Борис"),
      );
      const alexText = alex?.querySelector(".plain")?.textContent || "";
      return {
        names,
        stateNames: users.map((m) => (m.hero && m.hero.name) || ""),
        alexSnapshot: (alexTurn && alexTurn.hero && alexTurn.hero.name) || "",
        alexPresent: !!alex,
        borisPresent: !!boris,
        alexText,
        alexAvatar: !!alex?.querySelector(".msg-avatar img"),
        borisAvatar: !!boris?.querySelector(".msg-avatar img"),
        currentHero: st.player_character?.id || "",
      };
    });
    if (!heroSwitch.alexPresent || !heroSwitch.borisPresent
        || !heroSwitch.alexText.includes("продолжают разговор")
        || !heroSwitch.alexAvatar || !heroSwitch.borisAvatar
        || heroSwitch.alexSnapshot !== "Александр"
        || heroSwitch.stateNames.at(-1) !== "Борис"
        || heroSwitch.currentHero !== borisId) {
      failed += 1;
      console.log("[FAIL] switching hero preserves old user turns", heroSwitch);
    } else {
      console.log("ok   switching hero keeps old turns with the old hero and labels new turns with the new one");
    }
    await apiPost("/api/characters/player", { id: heroCardId });
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(240);

    // Part 4: memory inspector / editor in the World view.
    await showView("lorebook");
    await page.click("#btn-memory-inspect");
    await page.waitForSelector("textarea[data-field=json]", { timeout: 3000 }).catch(() => {});
    const memInitial = await page.evaluate(() => {
      try {
        return JSON.parse(document.querySelector("textarea[data-field=json]")?.value || "{}");
      } catch (_) {
        return null;
      }
    });
    if (!memInitial || !Array.isArray(memInitial.scenes)
        || typeof memInitial.characters !== "object") {
      failed += 1;
      console.log("[FAIL] memory inspector modal", memInitial);
    } else {
      console.log("ok   memory inspector opens with structured memory JSON");
    }
    const memEdit = {
      ...memInitial,
      threads: ["Audit memory thread: find the silver key"],
      scenes: [{ id: "audit1", summary: "Audit scene about a silver key." }],
    };
    await page.locator("textarea[data-field=json]").fill(JSON.stringify(memEdit, null, 2));
    await page.locator(".modal-backdrop").last().locator(".primary").click();
    await page.waitForFunction(() => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 4000 }).catch(() => {});
    await page.waitForFunction(async () => {
      const d = await (await fetch("/api/memory")).json();
      return (d.memory?.threads || []).some((x) => String(x).includes("Audit memory"));
    }, { timeout: 4000 }).catch(() => {});
    const memSaved = await page.evaluate(async () => (await (await fetch("/api/memory")).json()).memory);
    if (!(memSaved.threads || []).some((x) => String(x).includes("Audit memory"))
        || (memSaved.scenes || []).length !== 1) {
      failed += 1;
      console.log("[FAIL] memory editor save", memSaved);
    } else {
      console.log("ok   memory editor saves edited JSON");
    }
    await page.click("#btn-memory-inspect");
    await page.waitForSelector("textarea[data-field=json]", { timeout: 3000 }).catch(() => {});
    if (shotsDir) {
      await page.screenshot({ path: path.join(shotsDir, "memory-inspector-light.png") });
    }
    await page.click('[data-extra-action="clear"]');
    await page.waitForTimeout(120);
    await page.locator(".modal-backdrop").last().locator(".primary").click();
    await page.waitForFunction(async () => {
      const d = await (await fetch("/api/memory")).json();
      return (d.memory?.threads || []).length === 0;
    }, { timeout: 4000 }).catch(() => {});
    const memCleared = await page.evaluate(async () => {
      const d = await (await fetch("/api/memory")).json();
      let ta = null;
      try { ta = JSON.parse(document.querySelector("textarea[data-field=json]")?.value || "{}"); } catch (_) { ta = null; }
      return { threads: d.memory?.threads || [], fieldThreads: ta?.threads || null };
    });
    if (memCleared.threads.length !== 0 || memCleared.fieldThreads === null
        || memCleared.fieldThreads.length !== 0) {
      failed += 1;
      console.log("[FAIL] memory clear action", memCleared);
    } else {
      console.log("ok   memory clear action resets server + editor");
    }
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 3000 }).catch(() => {});

    // Send → Stop replacement in the same slot while a stream is in flight.
    // The composer stays editable and the queue is fully usable (add, reorder,
    // inline edit, restore, delete) while the generation is still running.
    await showView("chat");
    let releaseStream = null;
    let intercepted = false;
    const release = new Promise((resolve) => { releaseStream = resolve; });
    await page.route("**/api/generate/stream", async (route) => {
      if (!intercepted) {
        intercepted = true;
        await release;
      }
      await route.continue();
    });
    await page.fill("#input", "Проверка слота отправки");
    await page.click("#btn-send");
    await page.waitForFunction(() => {
      const s = document.getElementById("btn-stop");
      return s && !s.classList.contains("hidden");
    }, { timeout: 3000 }).catch(() => {});
    const duringSend = await page.evaluate(() => {
      const send = document.getElementById("btn-send");
      const stop = document.getElementById("btn-stop");
      const slot = stop?.closest(".send-slot");
      const sr = send.getBoundingClientRect();
      const tr = stop.getBoundingClientRect();
      return {
        sendVisible: !send.classList.contains("hidden")
          && getComputedStyle(send).display !== "none",
        stopVisible: !stop.classList.contains("hidden")
          && getComputedStyle(stop).display !== "none",
        sameSlot: !!slot && send.closest(".send-slot") === slot,
        samePlace: Math.abs(sr.left - tr.left) <= 2 && Math.abs(sr.top - tr.top) <= 2
          || (sr.width === 0 && tr.width > 0),
      };
    });
    const chatBusyInput = await page.evaluate(() => {
      const inp = document.getElementById("input");
      return { disabled: !!inp?.disabled, readOnly: !!inp?.readOnly };
    });
    let chatQueueFlow = null;
    if (!chatBusyInput.disabled && !chatBusyInput.readOnly) {
      await page.fill("#input", "Очередь: первое");
      await page.keyboard.press("Control+Enter");
      await page.fill("#input", "Очередь: второе");
      await page.keyboard.press("Control+Enter");
      await page.waitForSelector("#chat-queue .q-row", { timeout: 2000 }).catch(() => {});
      const before = await page.evaluate(() => ({
        texts: [...document.querySelectorAll("#chat-queue .q-row .q-text")].map((x) => x.textContent),
        input: document.getElementById("input")?.value || "",
        actions: [...document.querySelectorAll("#chat-queue .q-row:first-child .q-btn")]
          .map((b) => b.dataset.action || ""),
      }));
      await page.click('#chat-queue .q-row:nth-child(2) [data-action="up"]');
      await page.waitForTimeout(40);
      const reordered = await page.evaluate(() =>
        [...document.querySelectorAll("#chat-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#chat-queue .q-row:first-child [data-action="edit"]');
      await page.waitForSelector("#chat-queue .q-input", { timeout: 1500 }).catch(() => {});
      await page.fill("#chat-queue .q-input", "Очередь: второе исправлено");
      await page.click('#chat-queue .q-row:first-child [data-action="save"]');
      await page.waitForTimeout(40);
      const edited = await page.evaluate(() =>
        [...document.querySelectorAll("#chat-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#chat-queue .q-row:nth-child(2) [data-action="delete"]');
      await page.waitForTimeout(40);
      const afterDelete = await page.evaluate(() =>
        [...document.querySelectorAll("#chat-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#chat-queue .q-row:first-child [data-action="restore"]');
      await page.waitForTimeout(40);
      const restored = await page.evaluate(() => ({
        texts: [...document.querySelectorAll("#chat-queue .q-row .q-text")].map((x) => x.textContent),
        hidden: document.getElementById("chat-queue")?.classList.contains("hidden"),
        input: document.getElementById("input")?.value || "",
      }));
      await page.fill("#input", "");
      chatQueueFlow = { before, reordered, edited, afterDelete, restored };
    }
    releaseStream();
    await page.waitForFunction(() => {
      const send = document.getElementById("btn-send");
      const stop = document.getElementById("btn-stop");
      return send && !send.classList.contains("hidden")
        && stop && stop.classList.contains("hidden");
    }, { timeout: 8000 }).catch(() => {});
    await page.unroute("**/api/generate/stream");
    const afterSend = await page.evaluate(() => ({
      sendVisible: !document.getElementById("btn-send").classList.contains("hidden"),
      stopVisible: !document.getElementById("btn-stop").classList.contains("hidden"),
    }));
    if (!intercepted || duringSend.sendVisible || !duringSend.stopVisible
        || !duringSend.sameSlot || !afterSend.sendVisible || afterSend.stopVisible) {
      failed += 1;
      console.log("[FAIL] send/stop replacement while streaming", { intercepted, duringSend, afterSend });
    } else {
      console.log("ok   Stop replaces Send in the same slot while generation runs");
    }
    const chatQueueOk = !!chatQueueFlow
      && chatQueueFlow.before.texts.join("|") === "Очередь: первое|Очередь: второе"
      && chatQueueFlow.before.input === ""
      && ["up", "down", "edit", "restore", "delete"]
        .every((a) => chatQueueFlow.before.actions.includes(a))
      && chatQueueFlow.reordered.join("|") === "Очередь: второе|Очередь: первое"
      && chatQueueFlow.edited.join("|") === "Очередь: второе исправлено|Очередь: первое"
      && chatQueueFlow.afterDelete.join("|") === "Очередь: второе исправлено"
      && chatQueueFlow.restored.texts.length === 0
      && chatQueueFlow.restored.hidden === true
      && chatQueueFlow.restored.input === "Очередь: второе исправлено";
    if (!chatQueueOk) {
      failed += 1;
      console.log("[FAIL] chat input/queue while streaming", { chatBusyInput, chatQueueFlow });
    } else {
      console.log("ok   chat composer stays editable; queue reorder/edit/delete/restore works while streaming");
    }

    // Wizard chat has the same contract while /api/wizard/chat is pending.
    await showView("wizard");
    await page.evaluate(() => document.querySelector('.wiz-tab[data-wmode="chat"]')?.click());
    await page.waitForTimeout(120);
    let releaseWiz = null;
    let wizIntercepted = false;
    const wizRelease = new Promise((resolve) => { releaseWiz = resolve; });
    await page.route("**/api/wizard/chat", async (route) => {
      if (!wizIntercepted) {
        wizIntercepted = true;
        await wizRelease;
      }
      await route.continue();
    });
    await page.fill("#wiz-chat-input", "Мастер: проверка ввода");
    await page.click("#btn-wiz-chat-send");
    await page.waitForFunction(() => {
      const s = document.getElementById("btn-wiz-chat-stop");
      return s && !s.classList.contains("hidden");
    }, { timeout: 3000 }).catch(() => {});
    const wizBusyInput = await page.evaluate(() => {
      const inp = document.getElementById("wiz-chat-input");
      return { disabled: !!inp?.disabled, readOnly: !!inp?.readOnly };
    });
    let wizQueueFlow = null;
    if (!wizBusyInput.disabled && !wizBusyInput.readOnly) {
      await page.fill("#wiz-chat-input", "Мастер: первое");
      await page.keyboard.press("Control+Enter");
      await page.fill("#wiz-chat-input", "Мастер: второе");
      await page.keyboard.press("Control+Enter");
      await page.waitForSelector("#wiz-queue .q-row", { timeout: 2000 }).catch(() => {});
      const before = await page.evaluate(() => ({
        texts: [...document.querySelectorAll("#wiz-queue .q-row .q-text")].map((x) => x.textContent),
        input: document.getElementById("wiz-chat-input")?.value || "",
        actions: [...document.querySelectorAll("#wiz-queue .q-row:first-child .q-btn")]
          .map((b) => b.dataset.action || ""),
      }));
      await page.click('#wiz-queue .q-row:nth-child(2) [data-action="up"]');
      await page.waitForTimeout(40);
      const reordered = await page.evaluate(() =>
        [...document.querySelectorAll("#wiz-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#wiz-queue .q-row:first-child [data-action="edit"]');
      await page.waitForSelector("#wiz-queue .q-input", { timeout: 1500 }).catch(() => {});
      await page.fill("#wiz-queue .q-input", "Мастер: второе исправлено");
      await page.click('#wiz-queue .q-row:first-child [data-action="save"]');
      await page.waitForTimeout(40);
      const edited = await page.evaluate(() =>
        [...document.querySelectorAll("#wiz-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#wiz-queue .q-row:nth-child(2) [data-action="delete"]');
      await page.waitForTimeout(40);
      const afterDelete = await page.evaluate(() =>
        [...document.querySelectorAll("#wiz-queue .q-row .q-text")].map((x) => x.textContent));
      await page.click('#wiz-queue .q-row:first-child [data-action="restore"]');
      await page.waitForTimeout(40);
      const restored = await page.evaluate(() => ({
        texts: [...document.querySelectorAll("#wiz-queue .q-row .q-text")].map((x) => x.textContent),
        hidden: document.getElementById("wiz-queue")?.classList.contains("hidden"),
        input: document.getElementById("wiz-chat-input")?.value || "",
      }));
      await page.fill("#wiz-chat-input", "");
      wizQueueFlow = { before, reordered, edited, afterDelete, restored };
    }
    releaseWiz();
    await page.waitForFunction(() => {
      const send = document.getElementById("btn-wiz-chat-send");
      const stop = document.getElementById("btn-wiz-chat-stop");
      return send && !send.classList.contains("hidden")
        && stop && stop.classList.contains("hidden");
    }, { timeout: 8000 }).catch(() => {});
    await page.unroute("**/api/wizard/chat");
    const wizAfter = await page.evaluate(() => ({
      sendVisible: !document.getElementById("btn-wiz-chat-send").classList.contains("hidden"),
      stopVisible: !document.getElementById("btn-wiz-chat-stop").classList.contains("hidden"),
    }));
    const wizQueueOk = wizIntercepted
      && wizAfter.sendVisible && !wizAfter.stopVisible
      && !!wizQueueFlow
      && wizQueueFlow.before.texts.join("|") === "Мастер: первое|Мастер: второе"
      && wizQueueFlow.before.input === ""
      && ["up", "down", "edit", "restore", "delete"]
        .every((a) => wizQueueFlow.before.actions.includes(a))
      && wizQueueFlow.reordered.join("|") === "Мастер: второе|Мастер: первое"
      && wizQueueFlow.edited.join("|") === "Мастер: второе исправлено|Мастер: первое"
      && wizQueueFlow.afterDelete.join("|") === "Мастер: второе исправлено"
      && wizQueueFlow.restored.texts.length === 0
      && wizQueueFlow.restored.hidden === true
      && wizQueueFlow.restored.input === "Мастер: второе исправлено";
    if (!wizQueueOk) {
      failed += 1;
      console.log("[FAIL] wizard chat input/queue while generating", {
        wizIntercepted, wizBusyInput, wizQueueFlow, wizAfter,
      });
    } else {
      console.log("ok   wizard composer stays editable; queue reorder/edit/delete/restore works while waiting");
    }
    await showView("chat");

    // Interface preferences: font size and +50% / +100% text-field width.
    // Both apply live through CSS variables, persist in localStorage and
    // reset cleanly back to 100%.
    const displayBase = await page.evaluate(() => {
      const comp = document.querySelector("#view-chat .composer");
      const msg = document.querySelector("#view-chat .msg");
      const prose = document.querySelector("#view-chat .msg .md, #view-chat .msg .plain");
      const cs = getComputedStyle(document.documentElement);
      return {
        bodyFont: parseFloat(cs.fontSize) || 0,
        proseFont: prose ? parseFloat(getComputedStyle(prose).fontSize) : 0,
        composer: comp ? Math.round(comp.getBoundingClientRect().width) : 0,
        msg: msg ? Math.round(msg.getBoundingClientRect().width) : 0,
        fontVar: cs.getPropertyValue("--font-scale").trim(),
        widthVar: cs.getPropertyValue("--text-width-scale").trim(),
      };
    });
    await showView("settings");
    const displayControls = await page.evaluate(() => {
      const prev = document.getElementById("wp-preview")?.getBoundingClientRect();
      const pad = document.querySelector("#view-settings .wp-pad")?.getBoundingClientRect();
      return {
        font: document.getElementById("cfg-font-scale")?.value || "",
        width: document.getElementById("cfg-text-width")?.value || "",
        fontOptions: [...document.querySelectorAll("#cfg-font-scale option")].map((o) => o.value),
        widthOptions: [...document.querySelectorAll("#cfg-text-width option")].map((o) => o.value),
        wpPadGap: prev && pad ? Math.round(pad.left - prev.right) : -999,
        wpPadTopDiff: prev && pad ? Math.round(pad.top - prev.top) : 999,
      };
    });
    if (displayControls.wpPadGap < 10 || Math.abs(displayControls.wpPadTopDiff) > 2) {
      failed += 1;
      console.log("[FAIL] wallpaper arrow pad sits right of the preview", displayControls);
    } else {
      console.log("ok   wallpaper arrow pad sits to the right of the preview");
    }
    await page.selectOption("#cfg-font-scale", "150");
    await page.selectOption("#cfg-text-width", "150");
    await showView("chat");
    await page.waitForTimeout(160);
    const display150 = await page.evaluate(() => {
      const comp = document.querySelector("#view-chat .composer");
      const msg = document.querySelector("#view-chat .msg");
      const prose = document.querySelector("#view-chat .msg .md, #view-chat .msg .plain");
      const cs = getComputedStyle(document.documentElement);
      return {
        bodyFont: parseFloat(cs.fontSize) || 0,
        proseFont: prose ? parseFloat(getComputedStyle(prose).fontSize) : 0,
        composer: comp ? Math.round(comp.getBoundingClientRect().width) : 0,
        msg: msg ? Math.round(msg.getBoundingClientRect().width) : 0,
        fontVar: cs.getPropertyValue("--font-scale").trim(),
        widthVar: cs.getPropertyValue("--text-width-scale").trim(),
        storedFont: localStorage.getItem("cm3-font-scale"),
        storedWidth: localStorage.getItem("cm3-text-width"),
      };
    });
    await showView("settings");
    await page.selectOption("#cfg-text-width", "200");
    await showView("chat");
    await page.waitForTimeout(160);
    const display200 = await page.evaluate(() => {
      const comp = document.querySelector("#view-chat .composer");
      const msg = document.querySelector("#view-chat .msg");
      const cs = getComputedStyle(document.documentElement);
      return {
        composer: comp ? Math.round(comp.getBoundingClientRect().width) : 0,
        msg: msg ? Math.round(msg.getBoundingClientRect().width) : 0,
        widthVar: cs.getPropertyValue("--text-width-scale").trim(),
        storedWidth: localStorage.getItem("cm3-text-width"),
      };
    });
    await showView("settings");
    await page.selectOption("#cfg-font-scale", "100");
    await page.selectOption("#cfg-text-width", "100");
    await showView("chat");
    await page.waitForTimeout(120);
    const displayReset = await page.evaluate(() => {
      const comp = document.querySelector("#view-chat .composer");
      const cs = getComputedStyle(document.documentElement);
      return {
        composer: comp ? Math.round(comp.getBoundingClientRect().width) : 0,
        fontVar: cs.getPropertyValue("--font-scale").trim(),
        widthVar: cs.getPropertyValue("--text-width-scale").trim(),
        storedFont: localStorage.getItem("cm3-font-scale"),
        storedWidth: localStorage.getItem("cm3-text-width"),
      };
    });
    const displayOk = displayControls.font === "100"
      && displayControls.width === "100"
      && displayControls.fontOptions.join(",") === "100,110,125,150"
      && displayControls.widthOptions.join(",") === "100,150,200"
      && displayBase.fontVar === "1" && displayBase.widthVar === "1"
      && display150.fontVar === "1.5" && display150.widthVar === "1.5"
      && display150.bodyFont > displayBase.bodyFont * 1.4
      && display150.proseFont > displayBase.proseFont * 1.4
      && display150.composer > displayBase.composer * 1.3
      && display150.msg > displayBase.msg * 1.3
      && display150.storedFont === "150" && display150.storedWidth === "150"
      && display200.widthVar === "2" && display200.storedWidth === "200"
      && display200.composer >= display150.composer
      && display200.composer > displayBase.composer * 1.4
      && display200.msg >= display150.msg
      && display200.msg > displayBase.msg * 1.4
      && displayReset.fontVar === "1" && displayReset.widthVar === "1"
      && displayReset.storedFont === "100" && displayReset.storedWidth === "100"
      && Math.abs(displayReset.composer - displayBase.composer) <= 2;
    if (!displayOk) {
      failed += 1;
      console.log("[FAIL] interface font size / text width preferences", {
        displayBase, displayControls, display150, display200, displayReset,
      });
    } else {
      console.log("ok   interface font size and +50%/+100% text width apply live and persist");
    }

    // Wallpaper readability veil: absent by default, appears with body.wp-on
    // on both model and user bubbles, keeping text on a translucent panel.
    const veilBefore = await page.evaluate(() => {
      const bubble = document.querySelector(
        "#view-chat .msg.assistant:not(.segmented) .msg-row > .bubble",
      );
      const cs = bubble ? getComputedStyle(bubble) : null;
      return cs ? { bg: cs.backgroundColor, pad: cs.paddingLeft } : null;
    });
    await page.evaluate(() => document.body.classList.add("wp-on"));
    await page.waitForTimeout(40);
    const veilAfter = await page.evaluate(() => {
      const a = document.querySelector(
        "#view-chat .msg.assistant:not(.segmented) .msg-row > .bubble",
      );
      const u = document.querySelector("#view-chat .msg.user .bubble");
      const cs = a ? getComputedStyle(a) : null;
      const uc = u ? getComputedStyle(u) : null;
      return {
        bg: cs ? cs.backgroundColor : "",
        pad: cs ? cs.paddingLeft : "",
        radius: cs ? cs.borderRadius : "",
        userBg: uc ? uc.backgroundColor : "",
      };
    });
    await page.evaluate(() => document.body.classList.remove("wp-on"));
    await page.waitForTimeout(30);
    const veilReset = await page.evaluate(() => {
      const bubble = document.querySelector(
        "#view-chat .msg.assistant:not(.segmented) .msg-row > .bubble",
      );
      const cs = bubble ? getComputedStyle(bubble) : null;
      return cs ? { bg: cs.backgroundColor, pad: cs.paddingLeft } : null;
    });
    if (!veilBefore || !veilAfter.bg || veilAfter.bg === veilBefore.bg
        || veilAfter.pad !== "14px" || veilAfter.radius !== "14px"
        || !veilAfter.userBg || !veilReset
        || veilReset.bg !== veilBefore.bg || veilReset.pad !== veilBefore.pad) {
      failed += 1;
      console.log("[FAIL] wallpaper translucent message veil", {
        veilBefore, veilAfter, veilReset,
      });
    } else {
      console.log("ok   wallpaper translucent message veils appear only with a wallpaper");
    }

    // Sidebar model chip: same 12px inset from the sidebar's side and bottom
    // (and uniform 8px inner padding like the profile card).
    const chipAlign = await page.evaluate(() => {
      const sb = document.querySelector(".sidebar").getBoundingClientRect();
      const chip = document.getElementById("model-chip").getBoundingClientRect();
      const cs = getComputedStyle(document.getElementById("model-chip"));
      return {
        left: Math.round(chip.left - sb.left),
        bottom: Math.round(sb.bottom - chip.bottom),
        padding: cs.padding,
      };
    });
    if (chipAlign.left <= 0 || Math.abs(chipAlign.left - chipAlign.bottom) > 1
        || chipAlign.padding !== "8px") {
      failed += 1;
      console.log("[FAIL] sidebar model chip alignment", chipAlign);
    } else {
      console.log("ok   sidebar model chip inset is equal from side and bottom");
    }

    // Touch: no trigger button — a single tap on a roleplay message toggles
    // its in-bubble toolbar (overlaying text, pinned bottom-right); second tap
    // hides it. Buttons are 44px targets; no overflow; edit action works.
    const touchCtx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
      deviceScaleFactor: 2,
      bypassCSP: true,
    });
    const tpage = await touchCtx.newPage();
    const touchErrors = [];
    tpage.on("pageerror", (e) => touchErrors.push("pageerror: " + e.message));
    tpage.on("console", (m) => { if (m.type() === "error") touchErrors.push(m.text()); });
    await tpage.goto(base + "/", { waitUntil: "networkidle" });
    await tpage.addScriptTag({ content: axeSrc });
    await tpage.waitForSelector("#messages .msg.row, #messages .msg .bubble", { timeout: 5000 })
      .catch(() => {});
    await tpage.waitForTimeout(300);
    const mobilePlaceholder = await tpage.evaluate(() => {
      const inp = document.getElementById("input");
      const comp = document.querySelector("#view-chat .composer");
      const dock = document.getElementById("composer-dock");
      const lastMsg = document.querySelector("#messages .msg");
      const cr = comp.getBoundingClientRect();
      const mr = lastMsg?.getBoundingClientRect();
      const dr = dock.getBoundingClientRect();
      return {
        fits: inp.scrollHeight <= inp.clientHeight + 1,
        height: Math.round(inp.getBoundingClientRect().height),
        composerWidth: Math.round(cr.width),
        messageWidth: mr ? Math.round(mr.width) : 0,
        bottomGap: Math.round(window.innerHeight - cr.bottom),
        dockHeight: Math.round(dr.height),
        msgPadBottom: parseFloat(getComputedStyle(document.getElementById("messages")).paddingBottom),
        placeholder: inp.placeholder.length,
        placeholderText: inp.placeholder,
        noHints: !/[↵]|Ctrl|Shift/.test(inp.placeholder),
      };
    });
    if (!mobilePlaceholder.fits || mobilePlaceholder.height < 20
        || mobilePlaceholder.composerWidth >= mobilePlaceholder.messageWidth
        || mobilePlaceholder.bottomGap < 20
        || mobilePlaceholder.msgPadBottom < mobilePlaceholder.dockHeight + 20
        || !mobilePlaceholder.noHints) {
      failed += 1;
      console.log("[FAIL] mobile composer/placeholder", mobilePlaceholder);
    } else {
      console.log("ok   mobile short placeholder (no key hints) fits; composer narrower with bottom gap");
    }
    const mobileTypeClear = await tpage.evaluate(() => {
      const inp = document.getElementById("input");
      const h0 = inp.getBoundingClientRect().height;
      inp.value = "Очень длинное сообщение\n".repeat(4);
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      const h1 = inp.getBoundingClientRect().height;
      inp.value = "";
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      const h2 = inp.getBoundingClientRect().height;
      return {
        h0: Math.round(h0),
        h1: Math.round(h1),
        h2: Math.round(h2),
        clearFits: inp.scrollHeight <= inp.clientHeight + 1,
      };
    });
    if (!(mobileTypeClear.h1 > mobileTypeClear.h0)
        || !mobileTypeClear.clearFits
        || Math.abs(mobileTypeClear.h2 - mobileTypeClear.h0) > 2) {
      failed += 1;
      console.log("[FAIL] mobile textarea grows/shrinks to placeholder", mobileTypeClear);
    } else {
      console.log("ok   mobile textarea grows with text and returns to full placeholder");
    }
    // World view on touch: hints and the tag row start folded into compact
    // summaries; tapping expands, tapping again folds, picking a tag folds
    // the tag panel while keeping the active tag visible in its summary.
    await tpage.evaluate(() => document.querySelector('.nav-btn[data-view="lorebook"]')?.click());
    await tpage.waitForTimeout(300);
    const worldFoldTouch = await tpage.evaluate(() => {
      const hints = document.getElementById("lb-hints");
      const tags = document.getElementById("lb-tags-fold");
      const hs = hints?.querySelector(".world-fold-summary")?.getBoundingClientRect();
      const ts = tags?.querySelector(".world-fold-summary")?.getBoundingClientRect();
      return {
        hintsOpen: !!hints?.open,
        hintsHeight: Math.round(hints?.getBoundingClientRect().height || 0),
        hintsSummaryH: Math.round(hs?.height || 0),
        tagsHidden: !!tags?.hidden,
        tagsOpen: !!tags?.open,
        tagsHeight: Math.round(tags?.getBoundingClientRect().height || 0),
        tagsSummaryH: Math.round(ts?.height || 0),
        tagsCount: document.querySelectorAll("#lb-tags .tag").length,
      };
    });
    await tpage.tap("#lb-hints .world-fold-summary");
    await tpage.waitForTimeout(160);
    const hintsExpanded = await tpage.evaluate(() => {
      const hints = document.getElementById("lb-hints");
      const mh = document.getElementById("lb-match-hint")?.getBoundingClientRect();
      return {
        open: !!hints?.open,
        height: Math.round(hints?.getBoundingClientRect().height || 0),
        hintVisible: !!mh && mh.height > 0 && mh.width > 0,
      };
    });
    await tpage.tap("#lb-hints .world-fold-summary");
    await tpage.waitForTimeout(140);
    const hintsFoldedAgain = await tpage.evaluate(() =>
      !document.getElementById("lb-hints")?.open);
    let tagFoldOk = true;
    if (!worldFoldTouch.tagsHidden && worldFoldTouch.tagsCount > 0) {
      await tpage.tap("#lb-tags-fold .world-fold-summary");
      await tpage.waitForTimeout(160);
      const tagsOpen = await tpage.evaluate(() => {
        const f = document.getElementById("lb-tags-fold");
        return {
          open: !!f?.open,
          height: Math.round(f?.getBoundingClientRect().height || 0),
          chipVisible: !!document.querySelector("#lb-tags .tag")?.getBoundingClientRect().height,
        };
      });
      const firstTag = await tpage.evaluate(() =>
        (document.querySelector("#lb-tags .tag")?.textContent || "").trim());
      await tpage.locator("#lb-tags .tag").first().tap();
      await tpage.waitForTimeout(160);
      const tagPicked = await tpage.evaluate(() => {
        const f = document.getElementById("lb-tags-fold");
        const meta = document.getElementById("lb-tags-meta")?.textContent || "";
        const chip = [...document.querySelectorAll("#lb-tags .tag")].find(
          (b) => b.classList.contains("active"),
        );
        return {
          open: !!f?.open,
          meta,
          active: (chip?.textContent || "").trim(),
        };
      });
      await tpage.tap("#lb-tags-fold .world-fold-summary");
      await tpage.waitForTimeout(120);
      await tpage.locator("#lb-tags .tag.active").first().tap();
      await tpage.waitForTimeout(140);
      const tagCleared = await tpage.evaluate(() => {
        const meta = document.getElementById("lb-tags-meta")?.textContent || "";
        return {
          activeChips: document.querySelectorAll("#lb-tags .tag.active").length,
          meta,
        };
      });
      tagFoldOk = tagsOpen.open && tagsOpen.height > worldFoldTouch.tagsHeight + 20
        && tagsOpen.chipVisible && !tagPicked.open && tagPicked.active === firstTag
        && tagPicked.meta.includes(firstTag) && tagCleared.activeChips === 0
        && !tagCleared.meta.includes(firstTag);
    }
    if (worldFoldTouch.hintsOpen || worldFoldTouch.hintsHeight > 64
        || worldFoldTouch.hintsSummaryH < 40
        || (!worldFoldTouch.tagsHidden
          && (worldFoldTouch.tagsOpen || worldFoldTouch.tagsHeight > 64
            || worldFoldTouch.tagsSummaryH < 40))
        || !hintsExpanded.open || hintsExpanded.height <= worldFoldTouch.hintsHeight + 20
        || !hintsExpanded.hintVisible || !hintsFoldedAgain || !tagFoldOk) {
      failed += 1;
      console.log("[FAIL] touch world hints/tags folds", {
        worldFoldTouch, hintsExpanded, hintsFoldedAgain, tagFoldOk,
      });
    } else {
      console.log("ok   touch World: hints and tags fold to compact pills; tag pick folds");
    }
    await tpage.evaluate(() => document.querySelector('.nav-btn[data-view="chat"]')?.click());
    await tpage.waitForTimeout(280);
    // Touch header field: starts folded to its toggle, opens on tap, folds on
    // a second tap, an outside tap, or when the chat scrolls.
    const touchHead0 = await tpage.evaluate(() => {
      const head = document.querySelector("#view-chat .view-head");
      const btn = document.getElementById("btn-chat-head");
      const br = btn.getBoundingClientRect();
      return {
        collapsed: head.classList.contains("head-collapsed"),
        expanded: btn.getAttribute("aria-expanded"),
        visible: getComputedStyle(btn).display !== "none" && br.width >= 30 && br.height >= 30,
        exportHidden: getComputedStyle(document.getElementById("btn-export")).display === "none",
        castVisible: (() => {
          const cast = document.getElementById("chat-cast");
          if (!cast) return false;
          const cr = cast.getBoundingClientRect();
          return getComputedStyle(cast).display !== "none" && cr.width > 0;
        })(),
      };
    });
    await tpage.tap("#btn-chat-head");
    await tpage.waitForTimeout(100);
    const touchHeadOpen = await tpage.evaluate(() => {
      const head = document.querySelector("#view-chat .view-head");
      const exp = document.getElementById("btn-export");
      return {
        collapsed: head.classList.contains("head-collapsed"),
        expanded: document.getElementById("btn-chat-head").getAttribute("aria-expanded"),
        exportVisible: getComputedStyle(exp).display !== "none"
          && exp.getBoundingClientRect().width > 0,
      };
    });
    await tpage.tap("#btn-chat-head");
    await tpage.waitForTimeout(100);
    const touchHeadTapClose = await tpage.evaluate(() =>
      document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    await tpage.tap("#btn-chat-head");
    await tpage.waitForTimeout(80);
    await tpage.tap("#messages");
    await tpage.waitForTimeout(100);
    const touchHeadOutsideStillOpen = await tpage.evaluate(() =>
      !document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    await tpage.waitForTimeout(HOVER_HIDE_MS + 80);
    const touchHeadOutsideClose = await tpage.evaluate(() =>
      document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    if (!touchHead0.collapsed || touchHead0.expanded !== "false" || !touchHead0.visible
        || !touchHead0.castVisible || !touchHead0.exportHidden || touchHeadOpen.collapsed
        || touchHeadOpen.expanded !== "true" || !touchHeadOpen.exportVisible
        || !touchHeadTapClose || !touchHeadOutsideStillOpen || !touchHeadOutsideClose) {
      failed += 1;
      console.log("[FAIL] touch chat header tap behavior", {
        touchHead0, touchHeadOpen, touchHeadTapClose, touchHeadOutsideStillOpen,
        touchHeadOutsideClose,
      });
    } else {
      console.log("ok   touch chat header folds to toggle, keeps cast visible; outside tap waits 600ms");
    }
    await tpage.tap("#btn-chat-head");
    await tpage.waitForTimeout(80);
    const touchHeadBeforeScroll = await tpage.evaluate(() => ({
      open: !document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"),
      top: document.getElementById("messages").scrollTop,
    }));
    await tpage.evaluate(() => {
      const msgs = document.getElementById("messages");
      msgs.scrollTop = Math.max(0, msgs.scrollTop - 40);
    });
    await tpage.waitForTimeout(100);
    const touchHeadScrollStillOpen = await tpage.evaluate(() =>
      !document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    await tpage.waitForTimeout(HOVER_HIDE_MS + 80);
    const touchHeadAfterScroll = await tpage.evaluate(() =>
      document.querySelector("#view-chat .view-head").classList.contains("head-collapsed"));
    if (!touchHeadBeforeScroll.open || !touchHeadScrollStillOpen || !touchHeadAfterScroll) {
      failed += 1;
      console.log("[FAIL] touch chat header hides on chat scroll after 600ms", {
        touchHeadBeforeScroll, touchHeadScrollStillOpen, touchHeadAfterScroll,
      });
    } else {
      console.log("ok   touch chat header hides after 600ms when the chat scrolls");
    }
    // Scroll-to-bottom button must stay above the composer (even when the
    // textarea grows) and act as the auto-scroll control.
    await tpage.evaluate(() => {
      const inp = document.getElementById("input");
      inp.value = "Длинное сообщение\n".repeat(5);
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      const msgs = document.getElementById("messages");
      const spacer = document.createElement("div");
      spacer.id = "audit-scroll-spacer";
      spacer.style.cssText = "flex:none;height:1200px";
      msgs.appendChild(spacer);
      msgs.scrollTop = 0;
      msgs.dispatchEvent(new Event("scroll"));
    });
    await tpage.waitForTimeout(160);
    const mobileScrollBtn = await tpage.evaluate(() => {
      const msgs = document.getElementById("messages");
      const btn = document.getElementById("btn-bottom");
      const comp = document.querySelector("#view-chat .composer").getBoundingClientRect();
      const dock = document.getElementById("composer-dock").getBoundingClientRect();
      const br = btn.getBoundingClientRect();
      const cs = getComputedStyle(btn);
      return {
        visible: !btn.classList.contains("hidden") && cs.display !== "none",
        bottomGap: Math.round(comp.top - br.bottom),
        dockGap: Math.round(dock.top - br.bottom),
        overlapsComposer: br.bottom > comp.top + 0.5,
        overlapsDock: br.bottom > dock.top + 0.5,
        dockHeight: Math.round(dock.height),
        cssBottom: parseFloat(cs.bottom) || 0,
        dockVar: parseFloat(getComputedStyle(document.documentElement)
          .getPropertyValue("--chat-dock-h")) || 0,
      };
    });
    if (!mobileScrollBtn.visible || mobileScrollBtn.bottomGap < 10
        || mobileScrollBtn.overlapsComposer || mobileScrollBtn.overlapsDock
        || mobileScrollBtn.cssBottom < mobileScrollBtn.dockHeight + 12
        || Math.abs(mobileScrollBtn.cssBottom - (mobileScrollBtn.dockVar + 14)) > 2) {
      failed += 1;
      console.log("[FAIL] scroll button clears composer on mobile", mobileScrollBtn);
    } else {
      console.log("ok   scroll-to-bottom button floats above the composer dock on mobile");
    }
    await tpage.click("#btn-bottom");
    await tpage.waitForTimeout(650);
    const mobileAutoScroll = await tpage.evaluate(() => {
      const msgs = document.getElementById("messages");
      const btn = document.getElementById("btn-bottom");
      return {
        nearBottom: msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 90,
        hidden: btn.classList.contains("hidden"),
        scrollTop: Math.round(msgs.scrollTop),
      };
    });
    if (!mobileAutoScroll.nearBottom || !mobileAutoScroll.hidden) {
      failed += 1;
      console.log("[FAIL] scroll button resumes autoscroll to bottom", mobileAutoScroll);
    } else {
      console.log("ok   scroll-to-bottom button jumps to bottom and resumes auto-scroll");
    }
    await tpage.evaluate(() => {
      document.getElementById("audit-scroll-spacer")?.remove();
      const inp = document.getElementById("input");
      inp.value = "";
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await tpage.waitForTimeout(160);
    await tpage.evaluate(() => document.querySelector('.nav-btn[data-view="wizard"]')?.click());
    await tpage.waitForTimeout(320);
    const wizPlaceholder = await tpage.evaluate(() => {
      const inp = document.getElementById("wiz-chat-input");
      const comp = document.querySelector("#wiz-chat-panel .composer");
      const cr = comp.getBoundingClientRect();
      return {
        fits: inp.scrollHeight <= inp.clientHeight + 1,
        height: Math.round(inp.getBoundingClientRect().height),
        composerWidth: Math.round(cr.width),
        vw: window.innerWidth,
        msgPadBottom: parseFloat(getComputedStyle(document.getElementById("wiz-chat-msgs")).paddingBottom),
        placeholderText: inp.placeholder,
        noHints: !/[↵]|Ctrl|Shift/.test(inp.placeholder),
      };
    });
    if (!wizPlaceholder.fits || wizPlaceholder.height < 20
        || wizPlaceholder.composerWidth >= wizPlaceholder.vw - 20
        || !wizPlaceholder.noHints) {
      failed += 1;
      console.log("[FAIL] wizard mobile placeholder/composer", wizPlaceholder);
    } else {
      console.log("ok   wizard chat short placeholder fits fully at once");
    }
    await tpage.evaluate(() => document.querySelector('.nav-btn[data-view="chat"]')?.click());
    await tpage.waitForTimeout(300);
    const getMobileToggle = () => tpage.evaluate(() => {
      const b = document.getElementById("btn-collapse");
      const r = b.getBoundingClientRect();
      const sr = b.querySelector("svg")?.getBoundingClientRect();
      return {
        collapsed: document.body.classList.contains("side-collapsed"),
        position: getComputedStyle(b).position,
        left: Math.round(r.left),
        top: Math.round(r.top),
        width: Math.round(r.width),
        height: Math.round(r.height),
        centerDiff: Math.round(Math.abs(r.top + r.height / 2 - window.innerHeight / 2)),
        bg: getComputedStyle(b).backgroundColor,
        iconCenterX: sr ? Math.abs((sr.left + sr.right) / 2 - (r.left + r.right) / 2) : 99,
        iconCenterY: sr ? Math.abs((sr.top + sr.bottom) / 2 - (r.top + r.bottom) / 2) : 99,
      };
    });
    const mobileToggleClosed = await getMobileToggle();
    await tpage.click("#btn-collapse");
    await tpage.waitForTimeout(360);
    const mobileToggleOpen = await getMobileToggle();
    const mobileSidebarUntouched = await tpage.evaluate(() => {
      const sb = document.querySelector(".sidebar");
      const nb = document.querySelector(".sidebar .nav-btn");
      return {
        paddingLeft: getComputedStyle(sb).paddingLeft,
        navLeft: Math.round(nb.getBoundingClientRect().left),
      };
    });
    await tpage.click("#btn-collapse");
    await tpage.waitForTimeout(360);
    const mobileToggleAgain = await getMobileToggle();
    const toggleSame = ["left", "top", "width", "height", "position"]
      .every((k) => mobileToggleClosed[k] === mobileToggleOpen[k]);
    const toggleSizeOk = Math.abs(mobileToggleClosed.width - 35) <= 1
      && Math.abs(mobileToggleClosed.height - 35) <= 1;
    const toggleCentered = mobileToggleClosed.iconCenterX <= 1.5
      && mobileToggleClosed.iconCenterY <= 1.5
      && mobileToggleOpen.iconCenterX <= 1.5
      && mobileToggleOpen.iconCenterY <= 1.5;
    if (!mobileToggleClosed.collapsed || mobileToggleClosed.position !== "fixed"
        || mobileToggleClosed.left > 2 || mobileToggleClosed.centerDiff > 3
        || !/0\.14/.test(mobileToggleClosed.bg)
        || mobileToggleOpen.collapsed || !toggleSame || !toggleSizeOk
        || !toggleCentered || mobileSidebarUntouched.paddingLeft !== "12px"
        || mobileSidebarUntouched.navLeft > 25
        || !mobileToggleAgain.collapsed) {
      failed += 1;
      console.log("[FAIL] mobile sidebar toggle behavior", {
        mobileToggleClosed, mobileToggleOpen, mobileToggleAgain,
        toggleSame, toggleSizeOk, toggleCentered, mobileSidebarUntouched,
      });
    } else {
      console.log("ok   mobile sidebar toggle: same edge spot open/closed, 35px, icon centered; nav untouched");
    }
    const touchInfo = await tpage.evaluate(() => {
      const tools = [...document.querySelectorAll("#messages .msg-row .msg-tools")];
      const overflow = document.documentElement.scrollWidth
        > document.documentElement.clientWidth + 1;
      return {
        triggers: document.querySelectorAll(".msg-actions-trigger").length,
        sheets: document.querySelectorAll(".action-sheet").length,
        tools: tools.length,
        hidden: tools.length > 0
          && tools.every((t) => getComputedStyle(t).display === "none"),
        media: {
          coarse: matchMedia("(pointer: coarse)").matches,
          anyCoarse: matchMedia("(any-pointer: coarse)").matches,
          hoverNone: matchMedia("(hover: none)").matches,
        },
        overflow,
      };
    });
    if (touchInfo.triggers !== 0 || touchInfo.sheets !== 0 || !touchInfo.tools
        || !touchInfo.hidden || touchInfo.overflow) {
      failed += 1;
      console.log("[FAIL] touch message tools initial state", touchInfo);
    } else {
      console.log("ok   touch: no trigger button, in-bubble toolbar hidden until tap");
    }
    const targetBubble = tpage.locator("#messages .msg.assistant").first()
      .locator(".bubble").last();
    await targetBubble.click();
    await tpage.waitForTimeout(260);
    const touchOpen = await tpage.evaluate(() => {
      const wrap = document.querySelector("#messages .msg.assistant");
      const bubbles = wrap ? [...wrap.querySelectorAll(".bubble")] : [];
      const bubble = bubbles[bubbles.length - 1];
      const tools = wrap?.querySelector(".msg-tools");
      const cs = tools ? getComputedStyle(tools) : null;
      const tr = tools?.getBoundingClientRect();
      const br = bubble?.getBoundingClientRect();
      const btns = [...(tools?.querySelectorAll("button") || [])];
      const sizes = btns.map((b) => b.getBoundingClientRect());
      return {
        open: wrap?.classList.contains("tools-open") || false,
        display: cs?.display,
        opacity: cs?.opacity,
        pointer: cs?.pointerEvents,
        insideBubble: !!tools && tools.parentElement === bubble,
        inBottomRight: !!(tr && br)
          && tr.right <= br.right + 1 && br.right - tr.right <= 14
          && tr.bottom <= br.bottom + 1 && br.bottom - tr.bottom <= 14
          && tr.top >= br.top - 1 && tr.left >= br.left - 1,
        overlaysText: !!(tr && br) && tr.top < br.bottom && tr.left < br.right,
        buttons: btns.length,
        minTarget: sizes.length
          ? Math.min(...sizes.map((q) => Math.min(q.width, q.height))) : 0,
        infoTime: (tools?.querySelector(".msg-tools-time")?.textContent || "").trim(),
        overflow: document.documentElement.scrollWidth
          > document.documentElement.clientWidth + 1,
      };
    });
    if (!touchOpen.open || touchOpen.display !== "flex" || touchOpen.opacity !== "1"
        || !touchOpen.insideBubble || !touchOpen.inBottomRight
        || !touchOpen.overlaysText || touchOpen.buttons < 4
        || touchOpen.minTarget < 35 || touchOpen.minTarget >= 44 || !touchOpen.infoTime
        || touchOpen.overflow) {
      failed += 1;
      console.log("[FAIL] touch tap opens in-bubble toolbar", touchOpen);
    } else {
      console.log("ok   touch tap opens in-bubble toolbar over text at bottom-right");
    }
    // Spelling button opens a touch-friendly menu: manual check or auto mode.
    await tpage.click('#messages .msg.assistant .msg-tools [data-action="check"]');
    await tpage.waitForSelector(".action-menu .action-menu-item", { timeout: 3000 })
      .catch(() => {});
    const checkMenu = await tpage.evaluate(() => {
      const menu = document.querySelector(".action-menu");
      const items = [...(menu?.querySelectorAll(".action-menu-item") || [])];
      const mr = menu?.getBoundingClientRect();
      const sizes = items.map((i) => i.getBoundingClientRect());
      return {
        open: !!menu,
        items: items.length,
        minHeight: sizes.length ? Math.min(...sizes.map((q) => q.height)) : 0,
        inViewport: !!mr && mr.left >= 0 && mr.top >= 0
          && mr.right <= window.innerWidth + 1 && mr.bottom <= window.innerHeight + 1,
        role: menu?.getAttribute("role") || "",
      };
    });
    if (!checkMenu.open || checkMenu.items !== 2 || checkMenu.minHeight < 42
        || !checkMenu.inViewport || checkMenu.role !== "menu") {
      failed += 1;
      console.log("[FAIL] spelling check menu (touch)", checkMenu);
    } else {
      console.log("ok   spelling menu offers manual check + auto mode with large touch rows");
    }
    await tpage.click('.action-menu [data-action="auto-toggle"]');
    await tpage.waitForTimeout(400);
    const autoOn = await tpage.evaluate(async () => {
      const st = await fetch("/api/state").then((r) => r.json());
      return { cfg: !!(st.config && st.config.auto_lang_check) };
    });
    if (!autoOn.cfg) {
      failed += 1;
      console.log("[FAIL] spelling auto-mode toggle on", autoOn);
    } else {
      console.log("ok   spelling auto-mode turns on from the touch menu");
    }
    // turn it back off so later checks see the default
    await targetBubble.click();
    await tpage.waitForTimeout(220);
    await tpage.click('#messages .msg.assistant .msg-tools [data-action="check"]');
    await tpage.waitForSelector(".action-menu .action-menu-item", { timeout: 3000 })
      .catch(() => {});
    await tpage.click('.action-menu [data-action="auto-toggle"]');
    await tpage.waitForTimeout(400);
    const autoOff = await tpage.evaluate(async () => {
      const st = await fetch("/api/state").then((r) => r.json());
      return { cfg: !!(st.config && st.config.auto_lang_check) };
    });
    if (autoOff.cfg) {
      failed += 1;
      console.log("[FAIL] spelling auto-mode toggle off", autoOff);
    } else {
      console.log("ok   spelling auto-mode turns off from the touch menu");
    }
    // reopen toolbar for the remaining touch checks
    await targetBubble.click();
    await tpage.waitForTimeout(220);
    const touchViolations = await tpage.evaluate(async () => {
      const res = await window.axe.run(document, { resultTypes: ["violations"] });
      return res.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.length,
        targets: v.nodes.slice(0, 4).map((n) => n.target.join(" ")),
      }));
    });
    reportViolations("touch/inline-tools", touchViolations);
    if (shotsDir) {
      await tpage.screenshot({ path: path.join(shotsDir, "touch-inline-tools.png") });
    }
    await targetBubble.click();
    await tpage.waitForTimeout(220);
    const touchClosed = await tpage.evaluate(() => {
      const wrap = document.querySelector("#messages .msg.assistant");
      const tools = wrap?.querySelector(".msg-tools");
      return {
        open: wrap?.classList.contains("tools-open") || false,
        display: tools ? getComputedStyle(tools).display : "",
      };
    });
    if (touchClosed.open || touchClosed.display !== "none") {
      failed += 1;
      console.log("[FAIL] second touch tap hides toolbar", touchClosed);
    } else {
      console.log("ok   second tap hides the in-bubble toolbar");
    }
    await targetBubble.click();
    await tpage.waitForTimeout(220);
    await tpage.click('#messages .msg.assistant .msg-tools [data-action="edit"]');
    await tpage.waitForSelector(".modal [data-field=\"text\"]", { timeout: 3000 })
      .catch(() => {});
    const editFromTap = await tpage.evaluate(() => ({
      editOpen: !!document.querySelector(".modal [data-field=\"text\"]"),
    }));
    if (!editFromTap.editOpen) {
      failed += 1;
      console.log("[FAIL] touch toolbar edit action", editFromTap);
    } else {
      console.log("ok   touch toolbar edit action opens the editor");
    }
    await tpage.keyboard.press("Escape");
    await tpage.waitForFunction(() => document.querySelectorAll(".modal-backdrop").length === 0,
      { timeout: 3000 }).catch(() => {});
    await tpage.setViewportSize({ width: 320, height: 700 });
    await tpage.waitForTimeout(250);
    const bubble320 = tpage.locator("#messages .msg.assistant").first()
      .locator(".bubble").last();
    if (await bubble320.count()) await bubble320.click().catch(() => {});
    await tpage.waitForTimeout(200);
    const touchNarrow = await tpage.evaluate(() => ({
      overflow: document.documentElement.scrollWidth
        > document.documentElement.clientWidth + 1,
      open: !!document.querySelector("#messages .msg.tools-open"),
    }));
    if (touchNarrow.overflow || !touchNarrow.open) {
      failed += 1;
      console.log("[FAIL] touch 320px layout", touchNarrow);
    } else {
      console.log("ok   touch 320px layout with open toolbar stays in viewport");
    }
    if (shotsDir) {
      await tpage.screenshot({ path: path.join(shotsDir, "touch-chat-320.png") });
    }
    // View titles disappear when they cannot share the row with the action
    // frame, in every view; when the screen is wide enough they return.
    const titleFitNarrow = await tpage.evaluate(async () => {
      const out = {};
      const frame = () => new Promise((res) =>
        requestAnimationFrame(() => requestAnimationFrame(res)));
      for (const v of ["chat", "lorebook", "wizard", "settings"]) {
        document.querySelector(`.nav-btn[data-view="${v}"]`)?.click();
        await frame();
        const head = document.querySelector(`#view-${v} .view-head`);
        const h1 = head?.querySelector("h1");
        const actions = head?.querySelector(".head-actions");
        const hidden = !!h1?.classList.contains("title-hidden");
        const hr = h1?.getBoundingClientRect();
        const ar = actions?.getBoundingClientRect();
        const overlap = !hidden && !!h1 && !!actions
          && !(hr.right <= ar.left + 1 || hr.bottom <= ar.top + 1
            || ar.right <= hr.left + 1 || ar.bottom <= hr.top + 1);
        out[v] = {
          hidden,
          display: h1 ? getComputedStyle(h1).display : "",
          hasActions: !!actions,
          overlap,
          actionsInViewport: actions ? ar.right <= innerWidth + 1 : true,
        };
      }
      document.querySelector('.nav-btn[data-view="chat"]')?.click();
      await frame();
      return out;
    });
    const titleFitOk = titleFitNarrow.chat.display === "none"
      && titleFitNarrow.lorebook.hidden && titleFitNarrow.wizard.hidden
      && !titleFitNarrow.settings.hidden
      && Object.values(titleFitNarrow).every((x) =>
        !x.overlap && x.actionsInViewport);
    if (!titleFitOk) {
      failed += 1;
      console.log("[FAIL] view title hides when action frame does not fit", titleFitNarrow);
    } else {
      console.log("ok   view titles hide on narrow screens and never overlap actions");
    }
    await tpage.setViewportSize({ width: 700, height: 700 });
    await tpage.waitForTimeout(260);
    const titleFitWide = await tpage.evaluate(() => {
      const head = document.querySelector("#view-chat .view-head");
      const h1 = head?.querySelector("h1");
      const actions = head?.querySelector(".head-actions");
      const hidden = !!h1?.classList.contains("title-hidden");
      const hr = h1?.getBoundingClientRect();
      const ar = actions?.getBoundingClientRect();
      return {
        hidden,
        overlap: !hidden && !!h1 && !!actions
          && !(hr.right <= ar.left + 1 || hr.bottom <= ar.top + 1),
        actionsInViewport: !!actions && ar.right <= innerWidth + 1,
      };
    });
    if (titleFitWide.hidden || titleFitWide.overlap || !titleFitWide.actionsInViewport) {
      failed += 1;
      console.log("[FAIL] view title returns when it fits again", titleFitWide);
    } else {
      console.log("ok   view title returns when the row is wide enough");
    }
    if (touchErrors.length) consoleErrors.push(...touchErrors.map((x) => "touch: " + x));
    await touchCtx.close();

    // User image attachments: pick -> preview -> send with caption -> shown
    // inside the user message -> lightbox photo mode -> persists after reload.
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(350);
    await page.setInputFiles("#chat-file", {
      name: "scene-photo.png",
      mimeType: "image/png",
      buffer: tinyPng,
    });
    await page.waitForSelector("#chat-attachments .pending-image img", { timeout: 4000 });
    await page.waitForTimeout(150);
    const pendingImage = await page.evaluate(() => {
      const box = document.getElementById("chat-attachments");
      const im = box?.querySelector(".pending-image img");
      const rm = box?.querySelector(".pending-image-remove");
      return {
        hidden: box?.classList.contains("hidden") ?? true,
        count: box?.querySelectorAll(".pending-image").length || 0,
        srcOk: !!im && im.src.startsWith("data:image/jpeg;base64,"),
        removeName: rm?.getAttribute("aria-label") || "",
        attachName: document.getElementById("btn-attach")?.getAttribute("aria-label") || "",
      };
    });
    const userCountBefore = await page.evaluate(() =>
      document.querySelectorAll("#messages .msg.user").length);
    await page.fill("#input", "Посмотри на этот снимок");
    await page.click("#btn-send");
    await page.waitForFunction((n) =>
      document.querySelectorAll("#messages .msg.user").length > n,
    userCountBefore, { timeout: 6000 }).catch(() => {});
    await page.waitForFunction(() =>
      !document.getElementById("btn-send")?.classList.contains("hidden"),
    { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(350);
    const sentImage = await page.evaluate(() => {
      const msgs = [...document.querySelectorAll("#messages .msg.user")];
      const last = msgs[msgs.length - 1];
      const btn = last?.querySelector(".msg-image-btn");
      const im = btn?.querySelector("img");
      const bubble = last?.querySelector(".bubble");
      const br = bubble?.getBoundingClientRect();
      const ir = im?.getBoundingClientRect();
      return {
        hasBtn: !!btn,
        loaded: !!im && im.complete && im.naturalWidth > 0,
        srcOk: !!im && im.src.startsWith("data:image/jpeg;base64,"),
        insideBubble: !!btn && !!bubble && bubble.contains(btn),
        label: btn?.getAttribute("aria-label") || "",
        caption: (last?.querySelector(".plain")?.textContent || "").trim(),
        insideViewport: !!ir && ir.left >= 0 && ir.right <= innerWidth + 1,
        noOverflow: !ir || !br || ir.right <= br.right + 1,
        pendingCleared: !document.querySelector("#chat-attachments .pending-image"),
      };
    });
    await page.locator("#messages .msg.user .msg-image-btn").last().click();
    await page.waitForSelector(".avatar-lightbox.photo", { timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(200);
    const photoBox = await page.evaluate(() => {
      const m = document.querySelector(".avatar-lightbox.photo");
      const im = m?.querySelector(".avatar-lightbox-img");
      return {
        open: !!m,
        img: !!im && im.src.startsWith("data:image/jpeg;base64,"),
        fit: im ? getComputedStyle(im).objectFit : "",
      };
    });
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.querySelector(".avatar-lightbox"), { timeout: 3000 })
      .catch(() => {});
    await page.reload({ waitUntil: "networkidle" });
    await showView("chat");
    await page.waitForTimeout(400);
    const imgAfterReload = await page.evaluate(() => {
      const im = document.querySelector("#messages .msg.user .msg-image-btn img");
      return { count: document.querySelectorAll("#messages .msg-image-btn").length,
        loaded: !!im && im.complete && im.naturalWidth > 0 };
    });
    if (pendingImage.hidden || pendingImage.count !== 1 || !pendingImage.srcOk
        || !pendingImage.removeName || !pendingImage.attachName
        || !sentImage.hasBtn || !sentImage.loaded || !sentImage.srcOk
        || !sentImage.insideBubble || !sentImage.label
        || sentImage.caption !== "Посмотри на этот снимок"
        || !sentImage.insideViewport || !sentImage.noOverflow
        || !sentImage.pendingCleared || !photoBox.open || !photoBox.img
        || photoBox.fit !== "contain" || imgAfterReload.count < 1
        || !imgAfterReload.loaded) {
      failed += 1;
      console.log("[FAIL] user image attachment flow", {
        pendingImage, sentImage, photoBox, imgAfterReload,
      });
    } else {
      console.log("ok   user image attachment: preview, send with caption, photo lightbox, persists");
    }

    if (consoleErrors.length) {
      failed += 1;
      console.log("[FAIL] console errors:", consoleErrors.slice(0, 10));
    } else {
      console.log("ok   console clean");
    }
    await ctx.close();

    // Fresh locked start (e.g. after a server restart with a password set):
    // background theme/status probes answer 423 while locked — they must not
    // re-run showLock() and wipe the password the user is already typing.
    const lockPw = "locktest123";
    const lockCtx = await browser.newContext({
      viewport: { width: 900, height: 700 },
      bypassCSP: true,
    });
    const lockPage = await lockCtx.newPage();
    await lockPage.goto(base + "/", { waitUntil: "networkidle" });
    const lockSetup = await lockPage.evaluate(async (pw) => {
      const call = (path, body) =>
        fetch(path, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }).then((r) => r.json());
      const set = await call("/api/lock/set", { password: pw });
      const locked = await call("/api/lock/lock", {});
      return { set: !!set.ok, locked: !!locked.ok };
    }, lockPw);
    await lockPage.reload({ waitUntil: "networkidle" });
    await lockPage.waitForSelector("#lockscreen:not(.hidden)", { timeout: 3000 });
    await lockPage.waitForTimeout(150);
    await lockPage.type("#lock-pass", "12");
    await lockPage.waitForTimeout(3500); // >3 s theme probe interval
    const lockVal = await lockPage.inputValue("#lock-pass");
    if (!lockSetup.set || !lockSetup.locked || lockVal !== "12") {
      failed += 1;
      console.log("[FAIL] locked restart keeps typed password", { lockSetup, lockVal });
    } else {
      console.log("ok   locked restart keeps typed password across background probes");
    }
    await lockPage.fill("#lock-pass", lockPw);
    await lockPage.press("#lock-pass", "Enter");
    await lockPage
      .waitForFunction(() => document.getElementById("lockscreen")?.classList.contains("hidden"), {
        timeout: 5000,
      })
      .catch(() => {});
    await lockCtx.close();
  } catch (err) {
    failed += 1;
    console.error("ui-audit error:", err.message);
    if (serverErr) console.error(serverErr.slice(-1000));
  } finally {
    if (browser) await browser.close().catch(() => {});
    server.kill("SIGTERM");
    await new Promise((r) => setTimeout(r, 150));
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
  console.log(failed ? `UI AUDIT: ${failed} blocking problem(s)` : "UI AUDIT: OK");
  return failed ? 1 : 0;
}

process.exit(await main());
