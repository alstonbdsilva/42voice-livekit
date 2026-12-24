"use client";

import { Hash } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useUnsavedChanges } from "@/context/UnsavedChangesContext";
import type { WorkflowConfigurations } from "@/types/workflow-configurations";

interface DtmfSectionProps {
    workflowConfigurations: WorkflowConfigurations;
    workflowName: string;
    onSave: (configurations: WorkflowConfigurations, workflowName: string) => Promise<void>;
    publishReminder: string;
}

export function DtmfSection({
    workflowConfigurations,
    workflowName,
    onSave,
    publishReminder,
}: DtmfSectionProps) {
    const savedSend = Boolean(workflowConfigurations.dtmf_send_enabled);
    const savedReceive = Boolean(workflowConfigurations.dtmf_receive_enabled);
    const savedTimeout = Number(workflowConfigurations.dtmf_inter_digit_timeout_secs ?? 2);
    const savedTerminator = String(workflowConfigurations.dtmf_termination_digit ?? "#");
    const savedPrefix = String(workflowConfigurations.dtmf_prefix ?? "DTMF: ");

    const [sendEnabled, setSendEnabled] = useState(savedSend);
    const [receiveEnabled, setReceiveEnabled] = useState(savedReceive);
    const [timeoutSecs, setTimeoutSecs] = useState(savedTimeout);
    const [terminator, setTerminator] = useState(savedTerminator);
    const [prefix, setPrefix] = useState(savedPrefix);
    const [isSaving, setIsSaving] = useState(false);

    const isDirty =
        sendEnabled !== savedSend ||
        receiveEnabled !== savedReceive ||
        timeoutSecs !== savedTimeout ||
        terminator !== savedTerminator ||
        prefix !== savedPrefix;
    useUnsavedChanges("dtmf", isDirty);

    const handleSave = async () => {
        setIsSaving(true);
        try {
            await onSave(
                {
                    ...workflowConfigurations,
                    dtmf_send_enabled: sendEnabled,
                    dtmf_receive_enabled: receiveEnabled,
                    dtmf_inter_digit_timeout_secs: timeoutSecs,
                    dtmf_termination_digit: terminator,
                    dtmf_prefix: prefix,
                },
                workflowName,
            );
            toast.success(`DTMF settings saved. ${publishReminder}`);
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Failed to save DTMF settings");
        } finally {
            setIsSaving(false);
        }
    };

    return (
        <Card id="dtmf-configuration">
            <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                    <Hash className="h-4 w-4" />
                    DTMF / Keypad
                </CardTitle>
                <CardDescription>
                    These switches are the master DTMF controls for this agent. An attached DTMF tool can
                    narrow send or receive, but it cannot turn a switch back on after you disable it.
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
                <div className="flex items-center justify-between rounded-lg border p-4">
                    <div>
                        <Label htmlFor="agent-dtmf-send">Send DTMF</Label>
                        <p className="text-xs text-muted-foreground">
                            Master switch. When off, send_dtmf stays unavailable even if a DTMF tool is attached.
                        </p>
                    </div>
                    <Switch
                        id="agent-dtmf-send"
                        checked={sendEnabled}
                        onCheckedChange={setSendEnabled}
                    />
                </div>
                <div className="flex items-center justify-between rounded-lg border p-4">
                    <div>
                        <Label htmlFor="agent-dtmf-receive">Receive DTMF</Label>
                        <p className="text-xs text-muted-foreground">
                            Master switch. When off, caller keypad input is ignored even if a DTMF tool is attached.
                        </p>
                    </div>
                    <Switch
                        id="agent-dtmf-receive"
                        checked={receiveEnabled}
                        onCheckedChange={setReceiveEnabled}
                    />
                </div>
                <div className="grid gap-4 sm:grid-cols-3">
                    <div className="grid gap-2">
                        <Label htmlFor="agent-dtmf-timeout">Inter-digit timeout (seconds)</Label>
                        <Input
                            id="agent-dtmf-timeout"
                            type="number"
                            min={0.3}
                            max={10}
                            step={0.1}
                            value={timeoutSecs}
                            onChange={(e) => setTimeoutSecs(Number(e.target.value) || 2)}
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="agent-dtmf-terminator">End key</Label>
                        <Input
                            id="agent-dtmf-terminator"
                            value={terminator}
                            onChange={(e) => setTerminator(e.target.value)}
                            placeholder="# or * or empty"
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="agent-dtmf-prefix">Input prefix</Label>
                        <Input
                            id="agent-dtmf-prefix"
                            value={prefix}
                            onChange={(e) => setPrefix(e.target.value)}
                        />
                    </div>
                </div>
            </CardContent>
            <CardFooter className="justify-end gap-3 border-t pt-6">
                {isDirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
                <Button onClick={handleSave} disabled={isSaving || !isDirty}>
                    {isSaving ? "Saving..." : "Save DTMF"}
                </Button>
            </CardFooter>
        </Card>
    );
}
