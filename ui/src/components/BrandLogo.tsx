import { cn } from "@/lib/utils";

export function BrandLogo({
  className,
  inverse = false,
  mark = false,
}: {
  className?: string;
  inverse?: boolean;
  mark?: boolean;
}) {
  if (mark) {
    return (
      <div className={cn("flex items-center justify-center select-none", className)}>
        <img
          src="/42Voice_Logo.png"
          alt="42Voice"
          className="h-8 w-8 object-contain rounded-sm"
        />
      </div>
    );
  }

  return (
    <div className={cn("flex items-center gap-3 select-none tracking-tight", className)}>
      <img
        src="/42Voice_Logo.png"
        alt="42Voice"
        className="h-9 w-auto max-h-10 object-contain drop-shadow-xs shrink-0"
      />
      <div className="flex flex-col text-left leading-none">
        <span
          className={cn(
            "font-bold text-lg tracking-tight",
            inverse ? "text-white" : "text-foreground"
          )}
        >
          42Voice
        </span>
        <span className="text-[9px] font-semibold tracking-widest uppercase text-zinc-400 mt-1">
          COMMAND CENTRE
        </span>
      </div>
    </div>
  );
}

