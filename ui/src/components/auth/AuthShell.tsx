import type { ReactNode } from "react";

import { BrandLogo } from "@/components/BrandLogo";

export function AuthShell({
  children,
  enterpriseSlot,
}: {
  children: ReactNode;
  enterpriseSlot?: ReactNode;
}) {
  return (
    <div className="grid min-h-screen w-full bg-background lg:grid-cols-2">
      {/* Brand / value panel (LEFT) — visible on desktop */}
      <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-border/60 bg-zinc-950 p-10 lg:flex xl:p-14">
        {/* Ambient subtle grid background pattern */}
        <div
          className="absolute inset-0 bg-[linear-gradient(to_right,#27272a30_1px,transparent_1px),linear-gradient(to_bottom,#27272a30_1px,transparent_1px)] bg-[size:32px_32px]"
          aria-hidden
        />

        {/* Soft depth glow */}
        <div
          aria-hidden
          className="pointer-events-none absolute -left-20 top-1/3 size-[28rem] rounded-full opacity-15 blur-3xl"
          style={{ background: "radial-gradient(circle, #3b82f6, transparent 70%)" }}
        />

        {/* Top logo */}
        <div className="relative z-10">
          <BrandLogo inverse className="h-8" />
        </div>

        {/* Main headline and description */}
        <div className="relative z-10 max-w-lg space-y-4">
          <div className="inline-block rounded-xs border border-white/15 bg-white/[0.05] px-2.5 py-1 text-[10px] font-mono font-semibold tracking-wider text-zinc-400 uppercase">
            ENTERPRISE OPERATIONS
          </div>
          <h1 className="text-3xl font-bold leading-tight tracking-tight text-white xl:text-4xl">
            The 42Voice command centre for AI voice.
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            Manage every reseller, client, agent, invoice and renewal in one disciplined workspace. Built for control, audited end-to-end.
          </p>
        </div>

        {/* Spacer keeps the headline vertically centred between logo and bottom */}
        <div aria-hidden className="relative z-10" />
      </aside>

      {/* Form column (RIGHT) */}
      <main className="flex min-h-screen flex-col justify-center overflow-y-auto bg-background p-6 sm:p-12 lg:p-16">
        <div className="mx-auto w-full max-w-md space-y-6">
          {/* Mobile-only wordmark */}
          <div className="lg:hidden mb-4">
            <BrandLogo className="h-7" />
          </div>
          {children}
        </div>
      </main>
    </div>
  );
}

