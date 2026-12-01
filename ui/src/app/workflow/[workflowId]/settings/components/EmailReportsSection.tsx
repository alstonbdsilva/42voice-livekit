"use client";

import { Mail, Plus, X } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useUnsavedChanges } from "@/context/UnsavedChangesContext";
import type { WorkflowConfigurations } from "@/types/workflow-configurations";

export const MAX_REPORT_EMAILS = 10;
const EMAIL_PATTERN = /^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$/;

/** Split pasted text ("a@x.com, b@y.com; c@z.com") into trimmed, lower-cased candidates. */
export function splitEmails(text: string): string[] {
    return text
        .split(/[\s,;]+/)
        .map((part) => part.trim().toLowerCase())
        .filter(Boolean);
}

export function isValidReportEmail(value: string): boolean {
    return value.length <= 254 && EMAIL_PATTERN.test(value);
}

interface EmailReportsSectionProps {
    workflowConfigurations: WorkflowConfigurations;
    workflowName: string;
    onSave: (configurations: WorkflowConfigurations, workflowName: string) => Promise<void>;
    /** Shown after saving, e.g. "Publish the agent to apply the changes." */
    publishReminder: string;
}

export function EmailReportsSection({
    workflowConfigurations,
    workflowName,
    onSave,
    publishReminder,
}: EmailReportsSectionProps) {
    const saved = useMemo(
        () => ((workflowConfigurations.call_report_emails as string[] | undefined) ?? []).map((e) => e.toLowerCase()),
        [workflowConfigurations],
    );
    const savedOutbound = workflowConfigurations.call_report_outbound === true;
    const [emails, setEmails] = useState<string[]>(saved);
    const [outbound, setOutbound] = useState(savedOutbound);
    const [draft, setDraft] = useState("");
    const [error, setError] = useState<string | null>(null);
    const [isSaving, setIsSaving] = useState(false);

    const isDirty =
        outbound !== savedOutbound ||
        emails.length !== saved.length ||
        emails.some((email, index) => email !== saved[index]);
    useUnsavedChanges("email", isDirty);

    const addFromDraft = () => {
        const candidates = splitEmails(draft);
        if (candidates.length === 0) return;

        const invalid = candidates.filter((c) => !isValidReportEmail(c));
        if (invalid.length > 0) {
            setError(`"${invalid[0]}" is not a valid email address.`);
            return;
        }
        const next = [...emails];
        for (const candidate of candidates) {
            if (!next.includes(candidate)) next.push(candidate);
        }
        if (next.length > MAX_REPORT_EMAILS) {
            setError(`You can add up to ${MAX_REPORT_EMAILS} email addresses.`);
            return;
        }
        setEmails(next);
        setDraft("");
        setError(null);
    };

    const remove = (email: string) => {
        setEmails((current) => current.filter((e) => e !== email));
        setError(null);
    };

    const handleSave = async () => {
        // A half-typed address in the box is added first, so it is not lost.
        if (draft.trim()) {
            addFromDraft();
            return;
        }
        setIsSaving(true);
        try {
            await onSave(
                { ...workflowConfigurations, call_report_emails: emails, call_report_outbound: outbound },
                workflowName,
            );
            toast.success(`Email settings saved. ${publishReminder}`);
        } catch (err) {
            console.error("Failed to save email settings:", err);
        } finally {
            setIsSaving(false);
        }
    };

    return (
        <Card id="email-reports">
            <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                    <Mail className="h-4 w-4" />
                    Email Reports
                </CardTitle>
                <CardDescription>
                    When an inbound call ends, 42voice emails a report (caller, outcome, collected details, transcript and a
                    link to the conversation). It always goes to the owner of this agent. Add other people who should get the same
                    email.
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
                <div className="flex items-start justify-between gap-4 rounded-md border p-3">
                    <div className="space-y-1">
                        <Label htmlFor="report-outbound">Also email reports for outbound calls</Label>
                        <p className="text-xs text-muted-foreground">
                            One email per answered call, including campaign calls, so large campaigns send many emails.
                        </p>
                    </div>
                    <Switch id="report-outbound" checked={outbound} onCheckedChange={setOutbound} disabled={isSaving} />
                </div>

                <div className="space-y-2">
                    <Label htmlFor="report-email-input">Send the same report to</Label>
                    <div className="flex gap-2">
                        <Input
                            id="report-email-input"
                            type="text"
                            inputMode="email"
                            autoComplete="off"
                            placeholder="name@company.com (paste several, separated by commas)"
                            value={draft}
                            disabled={isSaving}
                            onChange={(e) => {
                                setDraft(e.target.value);
                                setError(null);
                            }}
                            onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                    e.preventDefault();
                                    addFromDraft();
                                }
                            }}
                        />
                        <Button type="button" variant="outline" onClick={addFromDraft} disabled={isSaving || !draft.trim()}>
                            <Plus className="mr-1 h-4 w-4" /> Add
                        </Button>
                    </div>
                    {error && <p className="text-xs text-red-600">{error}</p>}
                </div>

                {emails.length === 0 ? (
                    <p className="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground">
                        No extra recipients. Only the agent owner gets the report.
                    </p>
                ) : (
                    <ul className="space-y-1.5">
                        {emails.map((email) => (
                            <li
                                key={email}
                                className="flex items-center justify-between rounded-md border bg-muted/20 px-3 py-2 text-sm"
                            >
                                <span className="truncate">{email}</span>
                                <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    className="h-6 w-6"
                                    aria-label={`Remove ${email}`}
                                    disabled={isSaving}
                                    onClick={() => remove(email)}
                                >
                                    <X className="h-3.5 w-3.5" />
                                </Button>
                            </li>
                        ))}
                    </ul>
                )}

                <p className="text-xs text-muted-foreground">
                    Each person gets their own copy and cannot see the other addresses. Up to {MAX_REPORT_EMAILS} addresses. Reports
                    are sent for the same calls the owner already gets them for.
                </p>
            </CardContent>
            <CardFooter className="justify-end gap-3 border-t pt-6">
                {isDirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
                <Button onClick={handleSave} disabled={isSaving || (!isDirty && !draft.trim())}>
                    {isSaving ? "Saving..." : "Save Email Settings"}
                </Button>
            </CardFooter>
        </Card>
    );
}
