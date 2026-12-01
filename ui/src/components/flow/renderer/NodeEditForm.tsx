import { BookOpen, Database, type LucideIcon, MessageSquare, Settings, SlidersHorizontal, Wrench } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import type { NodeSpec } from "@/client/types.gen";

import { evaluateDisplayOptions } from "./displayOptions";
import { PropertyInput, type RendererContext } from "./PropertyInput";
import { getPropertyColumnSpan } from "./propertyRendererOptions";

export interface NodeEditFormProps {
    spec: NodeSpec;
    /** Current form values keyed by property name. */
    values: Record<string, unknown>;
    onChange: (next: Record<string, unknown>) => void;
    context: RendererContext;
}

const COLUMN_SPAN_CLASS: Record<number, string> = {
    1: "sm:col-span-1",
    2: "sm:col-span-2",
    3: "sm:col-span-3",
    4: "sm:col-span-4",
    5: "sm:col-span-5",
    6: "sm:col-span-6",
    7: "sm:col-span-7",
    8: "sm:col-span-8",
    9: "sm:col-span-9",
    10: "sm:col-span-10",
    11: "sm:col-span-11",
    12: "sm:col-span-12",
};

type TabId = "basics" | "prompt" | "behavior" | "extraction" | "tools" | "knowledge";

const TABS: { id: TabId; label: string; icon: LucideIcon }[] = [
    { id: "basics", label: "Basics", icon: Settings },
    { id: "prompt", label: "Prompt", icon: MessageSquare },
    { id: "behavior", label: "Behavior", icon: SlidersHorizontal },
    { id: "extraction", label: "Extraction", icon: Database },
    { id: "tools", label: "Tools", icon: Wrench },
    { id: "knowledge", label: "Knowledge Base", icon: BookOpen },
];

function tabForProperty(name: string): TabId {
    if (name === "name" || name.startsWith("greeting")) return "basics";
    if (name === "prompt") return "prompt";
    if (name.startsWith("extraction_")) return "extraction";
    if (name === "tool_uuids") return "tools";
    if (name === "document_uuids") return "knowledge";
    return "behavior";
}

/**
 * Generic node-edit form. Walks `spec.properties` once, evaluates each
 * property's `display_options` against current values, and renders the
 * visible properties through `<PropertyInput>`.
 *
 * Prompted nodes (start / agent / end / global) are split into a left tab nav
 * (Basics, Prompt, Behavior, ...) showing one group at a time; other nodes
 * (webhook, trigger, QA, integrations) keep the flat list. Every property
 * stays in `values` either way, so saving is unaffected.
 *
 * Wire format compatibility: form `values` are flat (matching the wire
 * format), so `display_options` references work directly. Sub-objects from
 * grouped fields (e.g. `pre_call_fetch`) live as separate flat fields here.
 */
export function NodeEditForm({ spec, values, onChange, context }: NodeEditFormProps) {
    const [activeTab, setActiveTab] = useState<TabId>("basics");

    const setProp = useCallback(
        (propName: string, propValue: unknown) => {
            onChange({ ...values, [propName]: propValue });
        },
        [values, onChange],
    );

    const visible = spec.properties.filter((p) =>
        evaluateDisplayOptions(p.display_options, values),
    );

    const groups = useMemo(() => {
        const out = new Map<TabId, typeof visible>();
        for (const p of visible) {
            const id = tabForProperty(p.name);
            out.set(id, [...(out.get(id) ?? []), p]);
        }
        return out;
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [spec, values]);

    const renderProps = (props: typeof visible) => (
        <div className="grid grid-cols-12 gap-3">
            {props.map((p) => {
                const columnSpan = getPropertyColumnSpan(p.renderer_options);
                return (
                    <div
                        key={p.name}
                        className={`col-span-12 ${COLUMN_SPAN_CLASS[columnSpan]}`}
                    >
                        <PropertyInput
                            spec={p}
                            value={values[p.name]}
                            onChange={(v) => setProp(p.name, v)}
                            context={context}
                        />
                    </div>
                );
            })}
        </div>
    );

    // Only prompted nodes get tabs; webhook / trigger / QA / integrations stay flat.
    if (!groups.has("prompt") || groups.size < 2) return renderProps(visible);

    const tabs = TABS.filter((t) => groups.has(t.id));
    const current = groups.has(activeTab) ? activeTab : tabs[0].id;

    return (
        <div className="flex h-[55vh] min-h-[320px]">
            <nav className="w-52 shrink-0 space-y-1 overflow-y-auto border-r pr-3">
                {tabs.map((t) => {
                    const Icon = t.icon;
                    const isActive = t.id === current;
                    return (
                        <button
                            key={t.id}
                            type="button"
                            onClick={() => setActiveTab(t.id)}
                            className={`flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left text-sm transition-colors ${
                                isActive
                                    ? "border-primary/30 bg-primary/15 font-medium text-foreground"
                                    : "border-transparent text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                            }`}
                        >
                            <Icon className="h-4 w-4 shrink-0" />
                            {t.label}
                        </button>
                    );
                })}
            </nav>
            <div className="min-w-0 flex-1 overflow-y-auto pl-6">
                {renderProps(groups.get(current) ?? [])}
            </div>
        </div>
    );
}
