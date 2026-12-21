"use client";

import { Languages } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useUnsavedChanges } from "@/context/UnsavedChangesContext";
import { cn } from "@/lib/utils";
import type { WorkflowConfigurations } from "@/types/workflow-configurations";

/** What an agent without a language runs in (the server's DEFAULT_AGENT_LANGUAGE). */
const DEFAULT_LANGUAGE = "en";

const MODES = [
    {
        value: "en",
        title: "English",
        text: "Listens for English and always replies in English, whatever language the caller uses. This is the default.",
    },
    {
        value: "multi",
        title: "Multilingual",
        text: "Understands and replies in the caller's language, such as Hindi or Marathi.",
    },
];

interface LanguageSectionProps {
    workflowConfigurations: WorkflowConfigurations;
    workflowName: string;
    onSave: (configurations: WorkflowConfigurations, workflowName: string) => Promise<void>;
    publishReminder: string;
}

export function LanguageSection({ workflowConfigurations, workflowName, onSave, publishReminder }: LanguageSectionProps) {
    const saved = workflowConfigurations.language || DEFAULT_LANGUAGE;
    const [language, setLanguage] = useState(saved);
    const [isSaving, setIsSaving] = useState(false);

    // A language set elsewhere (e.g. "hi-IN" through the API) stays selectable.
    const modes = MODES.some((mode) => mode.value === saved)
        ? MODES
        : [...MODES, { value: saved, title: saved, text: "Set through the API." }];

    const isDirty = language !== saved;
    useUnsavedChanges("language", isDirty);

    const handleSave = async () => {
        const next: WorkflowConfigurations = { ...workflowConfigurations, language };
        if (language !== "multi") {
            delete next.supported_languages;
        }
        setIsSaving(true);
        try {
            await onSave(next, workflowName);
            toast.success(`Language saved. ${publishReminder}`);
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Failed to save the language");
        } finally {
            setIsSaving(false);
        }
    };

    return (
        <Card id="language-configuration">
            <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                    <Languages className="h-4 w-4" />
                    Language
                </CardTitle>
                <CardDescription>
                    The language this agent listens and speaks in. Other agents are not affected.
                </CardDescription>
            </CardHeader>
            <CardContent>
                <RadioGroup value={language} onValueChange={setLanguage} className="grid gap-3 sm:grid-cols-2">
                    {modes.map((mode) => (
                        <Label
                            key={mode.value}
                            htmlFor={`language-${mode.value}`}
                            className={cn(
                                "flex cursor-pointer items-start gap-3 rounded-lg border p-4 font-normal transition-colors",
                                language === mode.value ? "border-primary bg-primary/10" : "hover:bg-muted/50",
                            )}
                        >
                            <RadioGroupItem
                                value={mode.value}
                                id={`language-${mode.value}`}
                                aria-label={mode.title}
                                className="mt-0.5"
                            />
                            <span className="space-y-1">
                                <span className="block text-sm font-medium">{mode.title}</span>
                                <span className="block text-xs leading-relaxed text-muted-foreground">{mode.text}</span>
                            </span>
                        </Label>
                    ))}
                </RadioGroup>
            </CardContent>
            <CardFooter className="justify-end gap-3 border-t pt-6">
                {isDirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
                <Button onClick={handleSave} disabled={isSaving || !isDirty}>
                    {isSaving ? "Saving..." : "Save Language"}
                </Button>
            </CardFooter>
        </Card>
    );
}
