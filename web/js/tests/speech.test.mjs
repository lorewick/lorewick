import test from "node:test";
import assert from "node:assert/strict";
import {
  speechText,
  speechLang,
  pickVoice,
  availableVoices,
  isSpeechSupported,
} from "../speech.js";

test("module imports without window", () => {
  assert.equal(isSpeechSupported(), false);
  assert.deepEqual(availableVoices(), []);
});

test("speechText strips markdown", () => {
  const src = "# Title\n- **bold** item\n> quote [link](http://x)\n`code`\n```js\nx=1\n```";
  const out = speechText(src);
  assert.ok(!out.includes("**"));
  assert.ok(!out.includes("#"));
  assert.ok(!out.includes("```"));
  assert.ok(!out.includes("http://x"));
  assert.ok(out.includes("Title"));
  assert.ok(out.includes("bold item"));
  assert.ok(out.includes("quote link"));
  assert.ok(out.includes("code"));
  assert.equal(speechText(""), "");
  assert.equal(speechText(null), "");
  assert.equal(speechText(42), "");
});

test("speechLang follows story_lang then interface", () => {
  assert.equal(speechLang({ story_lang: "ru", lang: "en" }), "ru-RU");
  assert.equal(speechLang({ story_lang: "en", lang: "ru" }), "en-US");
  assert.equal(speechLang({ story_lang: "", lang: "ru" }), "ru-RU");
  assert.equal(speechLang({ lang: "en" }), "en-US");
  assert.equal(speechLang({ story_lang: "pt-BR", lang: "en" }), "pt-BR");
  assert.equal(speechLang({ story_lang: "de", lang: "en" }), "de-DE");
  assert.equal(speechLang({ story_lang: "", lang: "es" }), "es-ES");
  assert.equal(speechLang({ story_lang: "", lang: "fr" }), "fr-FR");
  assert.equal(speechLang({ story_lang: "", lang: "it" }), "it-IT");
  assert.equal(speechLang({ story_lang: "", lang: "pl" }), "pl-PL");
  assert.equal(speechLang({ story_lang: "uk", lang: "en" }), "uk-UA");
  assert.equal(speechLang({ story_lang: "tr", lang: "en" }), "tr-TR");
  assert.equal(speechLang({ story_lang: "zh-Hans", lang: "en" }), "zh-CN");
  assert.equal(speechLang({ story_lang: "ja", lang: "en" }), "ja-JP");
  assert.equal(speechLang({ story_lang: "ko", lang: "en" }), "ko-KR");
  assert.equal(speechLang({ story_lang: "", lang: "id" }), "id-ID");
});

test("pickVoice prefers local matching and respects preferred", () => {
  const voices = [
    { name: "EN Remote", lang: "en-US", localService: false, voiceURI: "en-r" },
    { name: "EN Local", lang: "en-US", localService: true, voiceURI: "en-l" },
    { name: "RU Remote", lang: "ru-RU", localService: false, voiceURI: "ru-r" },
  ];
  assert.equal(pickVoice(voices, "en-US").name, "EN Local");
  assert.equal(pickVoice(voices, "ru-RU").name, "RU Remote");
  assert.equal(pickVoice(voices, "de-DE"), null);
  assert.equal(pickVoice([], "en-US"), null);
  assert.equal(pickVoice(null, "en-US"), null);
  assert.equal(pickVoice(voices, "en-US", "EN Remote").name, "EN Remote");
  assert.equal(pickVoice(voices, "en-US", "en-r").name, "EN Remote");
  assert.equal(pickVoice(voices, "en-US", "missing").name, "EN Local");
});
