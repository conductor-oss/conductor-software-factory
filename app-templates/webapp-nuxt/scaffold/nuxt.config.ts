// The Nuxt configuration. Nuxt 4 layout: the app in app/, the server (Nitro) in server/, code both import in shared/.
export default defineNuxtConfig({
  compatibilityDate: "2025-07-15",
  devtools: { enabled: false },
  // The UX theme's tokens and components, then the app's own styles (tokens only).
  css: ["~/assets/styles/tokens.css", "~/assets/styles/components.css", "~/assets/styles/app.css"],
  app: {
    head: {
      htmlAttrs: { lang: "en" },
      meta: [{ name: "description", content: "Write notes and have them summarised." }],
    },
  },
  routeRules: { "/": { redirect: "/notes" } },
  typescript: { strict: true },
});
