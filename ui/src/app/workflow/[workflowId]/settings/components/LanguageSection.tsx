"use client";

import { Languages } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
    Select,
    SelectContent,
    SelectGroup,
    SelectItem,
    SelectLabel,
    SelectSeparator,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { useUnsavedChanges } from "@/context/UnsavedChangesContext";
import type { WorkflowConfigurations } from "@/types/workflow-configurations";

/** What an agent without a language runs in (the server's DEFAULT_AGENT_LANGUAGE). */
const DEFAULT_LANGUAGE = "en";
const MULTI = "multi";

/**
 * Single languages the agent can be locked to. Codes match the server's
 * LANGUAGE_NAMES (api/services/agent_language.py). Accents can be added later as
 * regional codes such as "en-GB" or "es-MX"; the server already accepts them.
 */
const LANGUAGES: { value: string; label: string }[] = [
    { value: "en", label: "English" },
    { value: "ar", label: "Arabic" },
    { value: "bn", label: "Bengali" },
    { value: "nl", label: "Dutch" },
    { value: "fr", label: "French" },
    { value: "de", label: "German" },
    { value: "gu", label: "Gujarati" },
    { value: "hi", label: "Hindi" },
    { value: "it", label: "Italian" },
    { value: "ja", label: "Japanese" },
    { value: "kn", label: "Kannada" },
    { value: "ml", label: "Malayalam" },
    { value: "mr", label: "Marathi" },
    { value: "pt", label: "Portuguese" },
    { value: "pa", label: "Punjabi" },
    { value: "ru", label: "Russian" },
    { value: "es", label: "Spanish" },
    { value: "ta", label: "Tamil" },
    { value: "te", label: "Telugu" },
    { value: "ur", label: "Urdu" },
];

function describe(language: string, label: string): string {
    if (language === MULTI) {
        return "Understands and replies in the caller's language.";
    }
    const suffix = language === DEFAULT_LANGUAGE ? " This is the default." : "";
    return `Listens for ${label} and always replies in ${label}, whatever language the caller uses.${suffix} Pick a voice that can speak ${label}.`;
}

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
    const languages =
        saved === MULTI || LANGUAGES.some((option) => option.value === saved)
            ? LANGUAGES
            : [...LANGUAGES, { value: saved, label: `${saved} (set through the API)` }];
    const label =
        language === MULTI
            ? "Multilingual"
            : (languages.find((option) => option.value === language)?.label ?? language);

    const isDirty = language !== saved;
    useUnsavedChanges("language", isDirty);

    const handleSave = async () => {
        const next: WorkflowConfigurations = { ...workflowConfigurations, language };
        if (language !== MULTI) {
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
            <CardContent className="space-y-2">
                <Label htmlFor="agent-language">Agent language</Label>
                <Select value={language} onValueChange={setLanguage}>
                    <SelectTrigger id="agent-language" className="w-full sm:w-72">
                        <SelectValue placeholder="Select a language" />
                    </SelectTrigger>
                    <SelectContent>
                        <SelectItem value={MULTI}>Multilingual</SelectItem>
                        <SelectSeparator />
                        <SelectGroup>
                            <SelectLabel>One language only</SelectLabel>
                            {languages.map((option) => (
                                <SelectItem key={option.value} value={option.value}>
                                    {option.label}
                                </SelectItem>
                            ))}
                        </SelectGroup>
                    </SelectContent>
                </Select>
                <p className="text-xs leading-relaxed text-muted-foreground">{describe(language, label)}</p>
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
