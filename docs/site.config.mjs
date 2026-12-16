// Steering config for the documentation site, built by remote-astro-theme from docs/content/.
export default {
  // Pinned: the theme has no release tags, and following a branch would let it change this site.
  theme:
    "mindovermachine-dev/mom-doc-theme@113f5c478db35a165be38a3a4c9822b109b91e44",
  title: "Policy System",
  site: "https://docs.mindovermachine.dev",
  rootRedirect: null,
  defaultLocale: "root",
  locales: { root: { label: "English", lang: "en" } },
  astro: { base: "/policy-system" },
  social: [
    {
      icon: "github",
      label: "GitHub",
      href: "https://github.com/mindovermachine-dev/policy-system",
    },
  ],
  sidebar: [
    {
      label: "Get started",
      items: [
        "get-started",
        {
          label: "Evaluate",
          items: ["get-started/evaluate", "get-started/evaluate/server", "get-started/evaluate/client"],
        },
      ],
    },
    { label: "Use", items: [{ autogenerate: { directory: "use" } }] },
    { label: "Install", items: ["install", "install/server", "install/argocd", "install/azure", "install/language-model", "install/identity-provider", "install/client"] },
    {
      label: "Operate",
      items: [
        "operate",
        "operate/evaluator",
        "operate/evaluator-hostname",
        "operate/production",
        "operate/upgrade-notes",
        "operate/access",
        "operate/backup",
        "operate/restore",
        "operate/graphs",
        "operate/audit-log",
        "operate/troubleshooting",
      ],
    },
    {
      label: "Concepts",
      items: [
        "concepts",
        "concepts/compliance-graph",
        "concepts/provenance",
        "concepts/policies",
        "concepts/duplicates",
        "concepts/directives",
        "concepts/imported-policies",
        "concepts/mutation-log",
      ],
    },
    {
      label: "Reference",
      items: [
        "reference",
        "reference/helm-values",
        "reference/identity-provider",
        "reference/intake-format",
        "reference/domain-model",
        "reference/status-and-metrics",
        "reference/service-limits",
        "reference/evaluator-security",
        "reference/evaluator-script",
      ],
    },
    {
      label: "Development",
      items: [
        "development",
        "development/setup",
        "development/testing",
        "development/checks",
        "development/coding-standards",
        "development/coding-standards/python",
        "development/triage",
        "development/releasing",
        "development/dependencies",
        "development/falkordb-image",
        "development/backup-verification",
        "development/evaluator-verification",
        "development/authentik-blueprint",
        "development/security-test",
      ],
    },
  ],
};
