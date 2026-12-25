export default defineNuxtPlugin(() => {
  useState("summariesEnabled", () => Boolean(process.env.CONDUCTOR_SERVER_URL));
});
