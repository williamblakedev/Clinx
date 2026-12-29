"use client";

import { useAuth } from "@/lib/auth";
import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [["/", "Documents"], ["/queue", "Review queue"], ["/metrics", "Metrics"]];

export function NavBar() {
  const { user, logout } = useAuth();
  const path = usePathname();
  const links = user?.role === "admin" ? [...LINKS, ["/admin/users", "Users"]] : LINKS;

  return (
    <header className="mx-auto flex max-w-[1360px] flex-wrap items-baseline gap-x-8 gap-y-3 px-4 pt-6 sm:px-8">
      <Link href="/" className="heading text-2xl">
        Clinx
      </Link>
      {user && (
        <>
          <nav className="order-last flex w-full flex-wrap gap-x-5 text-[0.9375rem] sm:order-none sm:w-auto sm:gap-x-7">
            {links.map(([to, label]) => (
              <Link
                key={to}
                href={to}
                aria-current={path === to || (to === "/" && path.startsWith("/documents")) ? "page" : undefined}
                className="py-1.5 text-ink-2 hover:text-ink aria-[current=page]:text-ink aria-[current=page]:underline aria-[current=page]:underline-offset-[0.4em]"
              >
                {label}
              </Link>
            ))}
          </nav>
          <div className="ml-auto flex items-baseline gap-4 text-sm">
            <span className="hidden text-ink-3 md:inline">
              {user.email}, {user.role}
            </span>
            <button type="button" onClick={logout} className="link">
              Sign out
            </button>
          </div>
        </>
      )}
    </header>
  );
}
