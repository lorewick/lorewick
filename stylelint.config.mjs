/* Dev-only Stylelint config (stylelint 16, Node 18-compatible pins).
   Keeps the CSS syntactically sound and consistent with the design system.
   The pure notation/formatting rules that would force a full-file rewrite
   of the existing hand-written stylesheet are disabled on purpose; the
   design-token and contrast rules live in tests/test_design.py. */

export default {
  extends: ["stylelint-config-standard"],
  rules: {
    "selector-class-pattern": null,
    "custom-property-pattern": null,
    "no-descending-specificity": null,
    "no-duplicate-selectors": null,
    "declaration-block-no-redundant-longhand-properties": null,
    "declaration-block-single-line-max-declarations": null,
    "at-rule-empty-line-before": null,
    "comment-empty-line-before": null,
    "declaration-empty-line-before": null,
    "rule-empty-line-before": null,
    "color-function-notation": null,
    "alpha-value-notation": null,
    "color-hex-length": null,
    "property-no-vendor-prefix": null,
    "media-feature-range-notation": null,
  },
};
