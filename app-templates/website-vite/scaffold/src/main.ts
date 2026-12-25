// Small interactions shared by every page. Content is in the HTML; this script only enhances it, and every page reads
// with it turned off.
document.documentElement.classList.add("js");

// The menu button below 860px (the theme's ui-site-header, data-menu-toggle).
document.querySelectorAll<HTMLButtonElement>("[data-menu-toggle]").forEach((button) =>
  button.addEventListener("click", () => {
    const header = button.closest<HTMLElement>(".ui-site-header");
    if (!header) return;
    const open = header.dataset.open !== "true";
    header.dataset.open = String(open);
    button.setAttribute("aria-expanded", String(open));
  }),
);

// Content rises in as it scrolls into view (ui-reveal); with reduced motion the theme shows it at once.
const reveal = document.querySelectorAll<HTMLElement>(".ui-reveal");
if ("IntersectionObserver" in window) {
  const io = new IntersectionObserver((entries) => entries.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add("is-visible"); io.unobserve(e.target); }
  }), { rootMargin: "0px 0px -8% 0px" });
  reveal.forEach((el) => io.observe(el));
} else reveal.forEach((el) => el.classList.add("is-visible"));
