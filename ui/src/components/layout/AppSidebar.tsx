"use client";

import {
  AlertTriangle,
  AudioLines,
  Bot,
  Building2,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Coins,
  FileText,
  Home,
  Landmark,
  type LucideIcon,
  Megaphone,
  MessageSquare,
  Package,
  Phone,
  Receipt,
  Terminal,
  UserRound,
  Workflow,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import React from "react";

import { BrandLogo } from "@/components/BrandLogo";
import { SidebarTeamSwitcher } from "@/components/layout/SidebarTeamSwitcher";
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  SidebarTrigger,
  useSidebar,
} from "@/components/ui/sidebar";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useTelephonyConfigWarnings } from "@/context/TelephonyConfigWarningsContext";
import type { LocalUser } from "@/lib/auth";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

type SidebarNavItem = {
  title: string;
  url: string;
  icon: LucideIcon;
  showsTelephonyWarning?: boolean;
  /** Hidden for everyone except Super Admins. */
  superAdminOnly?: boolean;
  /** Hidden for everyone except platform developers. */
  developerOnly?: boolean;
};

type SidebarNavSection = {
  label?: string;
  items: SidebarNavItem[];
};

const TELEPHONY_WARNING_COPY = "Action required";

const NAV_SECTIONS: SidebarNavSection[] = [
  {
    items: [
      {
        title: "Dashboard",
        url: "/overview",
        icon: Home,
      },
      {
        title: "Financial Dashboard",
        url: "/superadmin/finance",
        icon: Landmark,
        superAdminOnly: true,
      },
      {
        title: "Voice Agents",
        url: "/workflow",
        icon: Workflow,
      },
      {
        title: "Conversations",
        url: "/conversations",
        icon: MessageSquare,
      },
      {
        title: "Campaigns",
        url: "/campaigns",
        icon: Megaphone,
      },
      {
        title: "Telephony",
        url: "/telephony-configurations",
        icon: Phone,
        showsTelephonyWarning: true,
      },
      {
        title: "Calendar",
        url: "/calendar",
        icon: CalendarDays,
      },
      {
        title: "Plans",
        url: "/plans",
        icon: Package,
      },
      {
        title: "Tools",
        url: "/tools",
        icon: Wrench,
      },
      {
        title: "Recordings",
        url: "/recordings",
        icon: AudioLines,
      },
      {
        title: "Reports",
        url: "/reports",
        icon: FileText,
      },
    ],
  },
  {
    label: "Admin & Partners",
    items: [
      {
        title: "Partners",
        url: "/superadmin/partners",
        icon: Building2,
      },
      {
        title: "Clients",
        url: "/superadmin/users",
        icon: UserRound,
      },
      {
        // Every agent on the platform; super admins can open and edit any of them.
        title: "All Agents",
        url: "/superadmin/agents",
        icon: Bot,
      },
      {
        // Price minutes from provider cost + profit and publish plans for clients to buy.
        title: "Plans & Pricing",
        url: "/superadmin/plans",
        icon: Package,
      },
      {
        // Billing operations: plans per currency, regions, trial, flags, cutover, org billing, webhooks.
        title: "Billing Admin",
        url: "/superadmin/billing",
        icon: Receipt,
      },
      {
        title: "Commission",
        url: "/superadmin/commission",
        icon: Coins,
      },
      {
        // Platform developers only: admins, maintenance, audit log, app logs.
        title: "Developer Console",
        url: "/developer",
        icon: Terminal,
        developerOnly: true,
      },
    ],
  },
];

export function AppSidebar() {
  const pathname = usePathname();
  const { state, isMobile, setOpenMobile } = useSidebar();
  const { provider, user } = useAuth();
  const {
    telnyxMissingWebhookPublicKeyCount,
    vonageMissingSignatureSecretCount,
  } = useTelephonyConfigWarnings();
  const hasTelephonyWarning =
    telnyxMissingWebhookPublicKeyCount > 0 ||
    vonageMissingSignatureSecretCount > 0;
  const isCollapsed = !isMobile && state === "collapsed";

  const isActive = (path: string) => pathname.startsWith(path);

  const handleMobileNavClick = () => {
    if (isMobile) {
      setOpenMobile(false);
    }
  };

  const SidebarLink = ({ item }: { item: SidebarNavItem }) => {
    const isItemActive = isActive(item.url);
    const Icon = item.icon;
    const showWarningDot = item.showsTelephonyWarning && hasTelephonyWarning;
    const tooltip = {
      children: (
        <div className="notranslate" translate="no">
          <p>{item.title}</p>
          {showWarningDot && (
            <p className="text-amber-600 dark:text-amber-400">{TELEPHONY_WARNING_COPY}</p>
          )}
        </div>
      ),
    };
    const warningIndicator = (
      <AlertTriangle
        aria-label="Action required on a telephony configuration"
        className={cn(
          "text-amber-500",
          isCollapsed ? "absolute -right-0.5 -top-0.5 h-3 w-3" : "ml-auto h-3.5 w-3.5"
        )}
      />
    );

    return (
      <SidebarMenuButton
        asChild
        tooltip={tooltip}
        className={cn(
          "rounded-sm text-sm font-medium transition-colors h-9 px-3",
          isItemActive
            ? "bg-zinc-950 text-white dark:bg-white dark:text-zinc-950 shadow-xs hover:bg-zinc-900 dark:hover:bg-zinc-100 hover:text-white dark:hover:text-zinc-950"
            : "text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-900 hover:text-zinc-950 dark:hover:text-white"
        )}
      >
        <Link
          href={item.url}
          onClick={handleMobileNavClick}
          className={cn("flex items-center gap-2.5", isCollapsed && "justify-center px-0")}
          translate="no"
        >
          <Icon
            className={cn(
              "h-4 w-4 shrink-0",
              isItemActive
                ? "text-white dark:text-zinc-950"
                : "text-zinc-500 dark:text-zinc-400 group-hover:text-zinc-950 dark:group-hover:text-white"
            )}
          />
          <span
            className={cn("notranslate min-w-0 flex-1 truncate", isCollapsed && "sr-only")}
            translate="no"
          >
            {item.title}
          </span>
          {showWarningDot && (
            isCollapsed ? (
              warningIndicator
            ) : (
              <Tooltip>
                <TooltipTrigger asChild>
                  {warningIndicator}
                </TooltipTrigger>
                <TooltipContent side="right">
                  <p>{TELEPHONY_WARNING_COPY}</p>
                </TooltipContent>
              </Tooltip>
            )
          )}
        </Link>
      </SidebarMenuButton>
    );
  };

  return (
    <Sidebar collapsible="icon" className="border-r border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 font-sans">
      <SidebarHeader className="h-14 border-b border-zinc-200 dark:border-zinc-800 px-4 flex flex-col justify-center bg-white dark:bg-zinc-950 notranslate" translate="no">
        <div className="flex items-center justify-between">
          <div className={cn("flex items-center gap-2", isCollapsed && "hidden")}>
            <Link
              href="/"
              className="notranslate flex items-center gap-2"
              translate="no"
            >
              <BrandLogo className="h-7" />
            </Link>
          </div>

          <SidebarTrigger className={cn("hover:bg-zinc-100 dark:hover:bg-zinc-900 rounded-sm", isCollapsed && "mx-auto")}>
            {isCollapsed ? (
              <ChevronRight className="h-4 w-4" />
            ) : (
              <ChevronLeft className="h-4 w-4" />
            )}
          </SidebarTrigger>
        </div>

        {provider === "stack" && (
          <div className={cn("mt-3 notranslate", isCollapsed && "hidden")} translate="no">
            <SidebarTeamSwitcher />
          </div>
        )}
      </SidebarHeader>

      <SidebarContent className={cn("notranslate px-2 py-2 flex-1 min-h-0 overflow-y-auto", isCollapsed && "px-0")} translate="no">
        {(() => {
          const localUser = user as LocalUser | undefined;
          const isSuperAdmin = Boolean(localUser?.is_superuser || localUser?.role === "superadmin");
          const isDeveloper = Boolean(localUser?.is_developer);
          const isPartner = Boolean(localUser?.role === "partner_admin" || localUser?.role === "partner");

          const sections: SidebarNavSection[] = NAV_SECTIONS.map((section) => {
            if (section.label === "Admin & Partners") {
              if (isSuperAdmin) {
                return { ...section, items: section.items.filter((item) => !item.developerOnly || isDeveloper) };
              } else if (isPartner) {
                return {
                  ...section,
                  items: [
                    { title: "Clients", url: "/partner/clients", icon: UserRound },
                    { title: "Commission", url: "/partner/commission", icon: Coins },
                  ],
                };
              } else {
                return { ...section, items: [] };
              }
            }
            return {
              ...section,
              items: section.items.filter((item) => !item.superAdminOnly || isSuperAdmin),
            };
          }).filter((section) => section.items.length > 0);

          return sections.map((section, index) => (
            <React.Fragment key={index}>
              {index > 0 && (
                <hr className="my-2 border-t border-zinc-200 dark:border-zinc-800" />
              )}
              <SidebarGroup className="mt-1">
                {section.label && (
                  <SidebarGroupLabel
                    className={cn(
                      "label-tiny px-3 mb-1.5 text-[10px] font-bold tracking-[0.18em] uppercase text-zinc-500 dark:text-zinc-400 notranslate",
                      isCollapsed && "hidden"
                    )}
                    translate="no"
                  >
                    {section.label}
                  </SidebarGroupLabel>
                )}
                <SidebarMenu className="space-y-1">
                  {section.items.map((item) => (
                    <SidebarMenuItem key={item.title}>
                      <SidebarLink item={item} />
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroup>
            </React.Fragment>
          ));
        })()}
      </SidebarContent>

      <SidebarRail />
    </Sidebar>
  );
}
