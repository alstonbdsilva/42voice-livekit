"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";

export interface DtmfToolConfigValues {
    enable_send: boolean;
    enable_receive: boolean;
    inter_digit_timeout_secs: number;
    termination_digit: string;
    prefix: string;
    digit_duration_ms: number;
    inter_digit_gap_ms: number;
}

export const DEFAULT_DTMF_TOOL_CONFIG: DtmfToolConfigValues = {
    enable_send: true,
    enable_receive: true,
    inter_digit_timeout_secs: 2,
    termination_digit: "#",
    prefix: "DTMF: ",
    digit_duration_ms: 250,
    inter_digit_gap_ms: 100,
};

export interface DtmfToolConfigProps {
    name: string;
    onNameChange: (name: string) => void;
    description: string;
    onDescriptionChange: (description: string) => void;
    config: DtmfToolConfigValues;
    onConfigChange: (config: DtmfToolConfigValues) => void;
}

export function DtmfToolConfig({
    name,
    onNameChange,
    description,
    onDescriptionChange,
    config,
    onConfigChange,
}: DtmfToolConfigProps) {
    const update = (patch: Partial<DtmfToolConfigValues>) => {
        onConfigChange({ ...config, ...patch });
    };

    return (
        <Card>
            <CardHeader>
                <CardTitle>DTMF Configuration</CardTitle>
                <CardDescription>
                    Let this agent press keypad digits and capture caller keypad input during telephony calls.
                </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
                <div className="grid gap-2">
                    <Label>Tool Name</Label>
                    <Input
                        value={name}
                        onChange={(e) => onNameChange(e.target.value)}
                        placeholder="e.g., Send DTMF"
                    />
                </div>

                <div className="grid gap-2">
                    <Label>Description</Label>
                    <p className="text-xs text-muted-foreground">
                        Tell the agent when to press keys, for example navigating an IVR or dialing an extension.
                    </p>
                    <Textarea
                        value={description}
                        onChange={(e) => onDescriptionChange(e.target.value)}
                        placeholder="Send DTMF tones to navigate a phone menu or enter an extension."
                        rows={3}
                    />
                </div>

                <div className="flex items-center justify-between rounded-lg border p-4">
                    <div>
                        <Label htmlFor="dtmf-enable-send">Send keypad digits</Label>
                        <p className="text-xs text-muted-foreground">
                            Allows send_dtmf only when the agent Send DTMF switch is also on.
                        </p>
                    </div>
                    <Switch
                        id="dtmf-enable-send"
                        checked={config.enable_send}
                        onCheckedChange={(checked) => update({ enable_send: checked })}
                    />
                </div>

                <div className="flex items-center justify-between rounded-lg border p-4">
                    <div>
                        <Label htmlFor="dtmf-enable-receive">Receive caller keypad input</Label>
                        <p className="text-xs text-muted-foreground">
                            Captures keypad input only when the agent Receive DTMF switch is also on.
                        </p>
                    </div>
                    <Switch
                        id="dtmf-enable-receive"
                        checked={config.enable_receive}
                        onCheckedChange={(checked) => update({ enable_receive: checked })}
                    />
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                    <div className="grid gap-2">
                        <Label htmlFor="dtmf-timeout">Inter-digit timeout (seconds)</Label>
                        <Input
                            id="dtmf-timeout"
                            type="number"
                            min={0.3}
                            max={10}
                            step={0.1}
                            value={config.inter_digit_timeout_secs}
                            onChange={(e) =>
                                update({ inter_digit_timeout_secs: Number(e.target.value) || 2 })
                            }
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="dtmf-terminator">End key</Label>
                        <Input
                            id="dtmf-terminator"
                            value={config.termination_digit}
                            onChange={(e) => update({ termination_digit: e.target.value })}
                            placeholder="# or * or leave empty"
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="dtmf-prefix">Received input prefix</Label>
                        <Input
                            id="dtmf-prefix"
                            value={config.prefix}
                            onChange={(e) => update({ prefix: e.target.value })}
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="dtmf-duration">Digit duration (ms)</Label>
                        <Input
                            id="dtmf-duration"
                            type="number"
                            min={70}
                            max={1000}
                            value={config.digit_duration_ms}
                            onChange={(e) =>
                                update({ digit_duration_ms: Number(e.target.value) || 250 })
                            }
                        />
                    </div>
                    <div className="grid gap-2">
                        <Label htmlFor="dtmf-gap">Gap between digits (ms)</Label>
                        <Input
                            id="dtmf-gap"
                            type="number"
                            min={50}
                            max={2000}
                            value={config.inter_digit_gap_ms}
                            onChange={(e) =>
                                update({ inter_digit_gap_ms: Number(e.target.value) || 100 })
                            }
                        />
                    </div>
                </div>
            </CardContent>
        </Card>
    );
}
