// The UX theme's React components: thin wrappers over components.css, the same in every theme. Reuse them first;
// a new component is built from the tokens and named `ui-<name>`.
import {
  useEffect, useId, useRef, useState,
  type ButtonHTMLAttributes, type InputHTMLAttributes, type KeyboardEvent, type ReactNode,
} from "react";

const cx = (...names: (string | false | undefined)[]) => names.filter(Boolean).join(" ");

type Variant = "default" | "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md" | "lg";

export function Button({ variant = "default", size = "md", loading = false, icon = false, className, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; loading?: boolean; icon?: boolean }) {
  return (
    <button
      className={cx("ui-button", variant !== "default" && `ui-button--${variant}`, size !== "md" && `ui-button--${size}`,
        icon && "ui-button--icon", loading && "ui-button--loading", className)}
      aria-busy={loading || undefined}
      {...rest}
    />
  );
}

export function TextField({ label, hint, error, ...rest }:
  InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string; error?: string }) {
  const id = useId();
  return (
    <div className="ui-field">
      <label className="ui-label" htmlFor={id}>{label}</label>
      <input id={id} className="ui-input" aria-invalid={error ? true : undefined}
        aria-describedby={error || hint ? `${id}-note` : undefined} {...rest} />
      {error ? <span id={`${id}-note`} className="ui-field__error">{error}</span>
        : hint ? <span id={`${id}-note`} className="ui-field__hint">{hint}</span> : null}
    </div>
  );
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="ui-switch">
      <input type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="ui-switch__track"><span className="ui-switch__thumb" /></span>
      {label}
    </label>
  );
}

export function Segmented<T extends string>({ options, value, onChange, label }:
  { options: { value: T; label: string }[]; value: T; onChange: (v: T) => void; label: string }) {
  return (
    <div className="ui-segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" className="ui-segmented__option" aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }:
  { tabs: { value: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="ui-tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.value} role="tab" className="ui-tabs__tab" aria-selected={t.value === value}
          onClick={() => onChange(t.value)}>{t.label}</button>
      ))}
    </div>
  );
}

export function Card({ children, interactive = false, onClick, className }:
  { children: ReactNode; interactive?: boolean; onClick?: () => void; className?: string }) {
  return (
    <section className={cx("ui-card", interactive && "ui-card--interactive", className)} onClick={onClick}
      tabIndex={interactive ? 0 : undefined}
      onKeyDown={interactive ? (e: KeyboardEvent) => { if (e.key === "Enter") onClick?.(); } : undefined}>
      {children}
    </section>
  );
}

export function List({ children }: { children: ReactNode }) {
  return <div className="ui-list" role="list">{children}</div>;
}

export function ListRow({ children, meta }: { children: ReactNode; meta?: ReactNode }) {
  return <div className="ui-list__row" role="listitem">{children}{meta ? <span className="ui-list__row-meta">{meta}</span> : null}</div>;
}

export function Badge({ children, tone }: { children: ReactNode; tone?: "primary" | "success" | "warning" | "danger" }) {
  return <span className={cx("ui-badge", tone && `ui-badge--${tone}`)}>{children}</span>;
}

export function Avatar({ name }: { name: string }) {
  const initials = name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  return <span className="ui-avatar" aria-label={name}>{initials}</span>;
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="ui-kbd">{children}</kbd>;
}

export function Progress({ value, label }: { value: number; label: string }) {
  return (
    <div className="ui-progress" role="progressbar" aria-label={label} aria-valuenow={value} aria-valuemin={0} aria-valuemax={100}>
      <div className="ui-progress__bar" style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
    </div>
  );
}

export function Skeleton({ width = "100%", height = 12 }: { width?: number | string; height?: number }) {
  return <div className="ui-skeleton" style={{ width, height }} aria-hidden="true" />;
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="ui-empty"><div className="ui-empty__title">{title}</div>{children}{action}</div>;
}

export function TopBar({ brand, children }: { brand: ReactNode; children?: ReactNode }) {
  return <header className="ui-topbar"><span className="ui-topbar__brand">{brand}</span><div className="ui-topbar__actions">{children}</div></header>;
}

export function Sidebar({ links }: { links: { href: string; label: string; current?: boolean; icon?: ReactNode }[] }) {
  return (
    <nav className="ui-sidebar" aria-label="Main">
      {links.map((l) => (
        <a key={l.href} className="ui-nav__link" href={l.href} aria-current={l.current ? "page" : undefined}>{l.icon}{l.label}</a>
      ))}
    </nav>
  );
}

// Escape closes an overlay, focus moves into it when it opens and returns to where it was when it closes: a dialog
// that left focus behind the scrim could not be used from the keyboard.
function useOverlay(open: boolean, onClose: () => void) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("keydown", esc); before?.focus?.(); };
  }, [open, onClose]);
  return box;
}

export function Dialog({ open, title, children, actions, onClose }:
  { open: boolean; title: string; children: ReactNode; actions?: ReactNode; onClose: () => void }) {
  const box = useOverlay(open, onClose);
  if (!open) return null;
  return (
    <>
      <div className="ui-scrim" onClick={onClose} />
      <div ref={box} tabIndex={-1} className="ui-dialog" role="dialog" aria-modal="true" aria-label={title}>
        <h2 className="ui-h2">{title}</h2>
        {children}
        {actions ? <div className="ui-dialog__actions">{actions}</div> : null}
      </div>
    </>
  );
}

export function Sheet({ open, children, onClose, label = "Sheet" }:
  { open: boolean; children: ReactNode; onClose: () => void; label?: string }) {
  const box = useOverlay(open, onClose);
  if (!open) return null;
  return (
    <>
      <div className="ui-scrim" onClick={onClose} />
      <div ref={box} tabIndex={-1} className="ui-sheet" role="dialog" aria-modal="true" aria-label={label}>
        <div className="ui-sheet__grabber" />{children}
      </div>
    </>
  );
}

export function Toast({ children, action, onAction }: { children: ReactNode; action?: string; onAction?: () => void }) {
  return (
    <div className="ui-toast" role="status">
      {children}
      {action ? <button className="ui-toast__action" onClick={onAction}>{action}</button> : null}
    </div>
  );
}

export type Command = { id: string; label: string; group: string; shortcut?: string; run: () => void };

// A command palette: open it with ⌘K / Ctrl+K, filter by typing, move with the arrows, run with Enter.
export function CommandPalette({ commands }: { commands: Command[] }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const key = (e: globalThis.KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  useEffect(() => { if (open) { setQuery(""); setActive(0); input.current?.focus(); } }, [open]);
  if (!open) return null;
  const shown = commands.filter((c) => c.label.toLowerCase().includes(query.toLowerCase()));
  const groups = [...new Set(shown.map((c) => c.group))];
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, shown.length - 1)); }
    if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    if (e.key === "Enter" && shown[active]) { shown[active].run(); setOpen(false); }
  };
  return (
    <>
      <div className="ui-scrim" onClick={() => setOpen(false)} />
      {/* Positioned by .ui-command--modal (the theme's z-index token, margins not a transform, so the entrance
          animation does not throw it sideways). */}
      <div className="ui-command ui-command--modal" role="dialog" aria-label="Command palette">
        <input ref={input} className="ui-command__input" placeholder="Type a command…" value={query} aria-label="Command"
          onChange={(e) => { setQuery(e.target.value); setActive(0); }} onKeyDown={onKey} />
        {groups.map((g) => (
          <div key={g} className="ui-command__group">
            <div className="ui-command__heading ui-eyebrow">{g}</div>
            {shown.filter((c) => c.group === g).map((c) => (
              <div key={c.id} className="ui-command__item" aria-selected={shown[active]?.id === c.id}
                onMouseEnter={() => setActive(shown.indexOf(c))} onClick={() => { c.run(); setOpen(false); }}>
                {c.label}{c.shortcut ? <Kbd>{c.shortcut}</Kbd> : null}
              </div>
            ))}
          </div>
        ))}
      </div>
    </>
  );
}
