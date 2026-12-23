/* Dev-only Prettier config. Since the INF-14 audit fix the whole web/ tree
   is formatted and `npm run format:check` is a blocking CI step (ci.sh +
   GitHub workflow). HTML style is aligned with .htmlvalidate.json
   (self-closing void elements, lowercase doctype). */

export default {
  printWidth: 100,
  semi: true,
  singleQuote: false,
  trailingComma: "all",
};
