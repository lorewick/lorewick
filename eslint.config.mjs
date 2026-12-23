/* Dev-only ESLint config (flat config, ESLint 9; Node 18-compatible pins).
   The app ships as native ESM with no build step; this only guards the
   source in web/js. Run: npm run lint:js (or `npx eslint web/js`). */

import js from "@eslint/js";
import globals from "globals";
import noUnsanitized from "eslint-plugin-no-unsanitized";

export default [
  { ignores: ["web/js/tests/**"] },
  js.configs.recommended,
  {
    files: ["web/js/**/*.js"],
    languageOptions: {
      ecmaVersion: 2024,
      sourceType: "module",
      globals: { ...globals.browser },
    },
    plugins: { "no-unsanitized": noUnsanitized },
    rules: {
      "no-unused-vars": [
        "warn",
        {
          argsIgnorePattern: "^_",
          varsIgnorePattern: "^_",
          caughtErrorsIgnorePattern: "^_",
        },
      ],
      "no-empty": ["warn", { allowEmptyCatch: true }],
      // XSS guard: innerHTML / insertAdjacentHTML must only receive values
      // the project can prove safe (escape-first renderMarkdown/renderPlain,
      // or server-escaped markup). Every intentional call carries a local
      // eslint-disable comment explaining why it is safe.
      "no-unsanitized/method": "error",
      "no-unsanitized/property": "error",
    },
  },
];
