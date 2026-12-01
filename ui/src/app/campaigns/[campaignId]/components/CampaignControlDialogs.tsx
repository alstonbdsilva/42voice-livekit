'use client';

import {
  Loader2,
  RotateCcw,
  StopCircle,
} from 'lucide-react';
import { useRouter } from 'next/navigation';
import React, { useState } from 'react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';

interface CampaignControlDialogsProps {
  campaignId: number;
  campaignName: string;
  isRerunOpen: boolean;
  setIsRerunOpen: (open: boolean) => void;
  isStopOpen: boolean;
  setIsStopOpen: (open: boolean) => void;
  getAccessToken: () => Promise<string>;
  onCampaignUpdated: () => void;
}

export function CampaignControlDialogs({
  campaignId,
  campaignName,
  isRerunOpen,
  setIsRerunOpen,
  isStopOpen,
  setIsStopOpen,
  getAccessToken,
  onCampaignUpdated,
}: CampaignControlDialogsProps) {
  const router = useRouter();

  // Re-run mode
  const [rerunMode, setRerunMode] = useState<'failed_only' | 'all' | 'redial_new'>('failed_only');
  const [isRerunning, setIsRerunning] = useState(false);

  // Redial options for redial_new
  const [redialName, setRedialName] = useState(`${campaignName} (Redial)`);
  const [redialVoicemail, setRedialVoicemail] = useState(true);
  const [redialNoAnswer, setRedialNoAnswer] = useState(true);
  const [redialBusy, setRedialBusy] = useState(true);

  // Stop state
  const [isStopping, setIsStopping] = useState(false);

  const handleExecuteRerun = async () => {
    setIsRerunning(true);
    try {
      const token = await getAccessToken();

      if (rerunMode === 'redial_new') {
        if (!redialVoicemail && !redialNoAnswer && !redialBusy) {
          toast.error('Select at least one redial reason');
          setIsRerunning(false);
          return;
        }

        const res = await fetch(`/api/v1/campaign/${campaignId}/redial`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            name: redialName || `${campaignName} (Redial)`,
            retry_on_voicemail: redialVoicemail,
            retry_on_no_answer: redialNoAnswer,
            retry_on_busy: redialBusy,
          }),
        });

        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'Failed to create redial campaign');
        }

        const newCamp = await res.json();
        toast.success('Redial campaign created successfully');
        setIsRerunOpen(false);
        router.push(`/campaigns/${newCamp.id}`);
        return;
      }

      // In-place restart (failed_only or all)
      const res = await fetch(`/api/v1/campaign/${campaignId}/restart`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ mode: rerunMode }),
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to restart campaign');
      }

      toast.success(
        rerunMode === 'failed_only'
          ? 'Failed/unanswered leads re-queued and campaign resumed'
          : 'All leads re-queued and campaign restarted'
      );
      setIsRerunOpen(false);
      onCampaignUpdated();
    } catch (err: unknown) {
      console.error(err);
      toast.error(err instanceof Error ? err.message : 'Failed to re-run campaign');
    } finally {
      setIsRerunning(false);
    }
  };

  const handleExecuteStop = async () => {
    setIsStopping(true);
    try {
      const token = await getAccessToken();
      const res = await fetch(`/api/v1/campaign/${campaignId}/stop`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to stop campaign');
      }

      toast.success('Campaign stopped');
      setIsStopOpen(false);
      onCampaignUpdated();
    } catch (err: unknown) {
      console.error(err);
      toast.error(err instanceof Error ? err.message : 'Failed to stop campaign');
    } finally {
      setIsStopping(false);
    }
  };

  return (
    <>
      {/* Re-run Campaign Dialog */}
      <Dialog open={isRerunOpen} onOpenChange={setIsRerunOpen}>
        <DialogContent className="sm:max-w-[520px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <RotateCcw className="h-5 w-5 text-primary" />
              Re-run / Restart Campaign
            </DialogTitle>
            <DialogDescription>
              Select how you would like to re-execute calls for <strong>{campaignName}</strong>.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            <RadioGroup
              value={rerunMode}
              onValueChange={(v) => setRerunMode(v as 'failed_only' | 'all' | 'redial_new')}
              className="space-y-3"
            >
              {/* Option 1: Failed / Unanswered only */}
              <div
                className={`flex items-start space-x-3 p-3 rounded-xl border transition-all cursor-pointer ${
                  rerunMode === 'failed_only'
                    ? 'border-primary bg-primary/5 shadow-xs'
                    : 'border-border hover:bg-muted/40'
                }`}
                onClick={() => setRerunMode('failed_only')}
              >
                <RadioGroupItem value="failed_only" id="opt-failed" className="mt-1" />
                <div className="flex-1">
                  <Label htmlFor="opt-failed" className="font-semibold text-xs cursor-pointer block">
                    Re-dial Failed & Unanswered Contacts Only (Recommended)
                  </Label>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Resets subscribers whose last call was busy, no-answer, voicemail, or failed. Contacts already reached will not be bothered again.
                  </p>
                </div>
              </div>

              {/* Option 2: Re-run entire campaign */}
              <div
                className={`flex items-start space-x-3 p-3 rounded-xl border transition-all cursor-pointer ${
                  rerunMode === 'all'
                    ? 'border-primary bg-primary/5 shadow-xs'
                    : 'border-border hover:bg-muted/40'
                }`}
                onClick={() => setRerunMode('all')}
              >
                <RadioGroupItem value="all" id="opt-all" className="mt-1" />
                <div className="flex-1">
                  <Label htmlFor="opt-all" className="font-semibold text-xs cursor-pointer block">
                    Re-run All Candidates from Start
                  </Label>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Re-queues every contact in this campaign and resets progress counters to 0 to run again from scratch.
                  </p>
                </div>
              </div>

              {/* Option 3: Redial to New Campaign */}
              <div
                className={`flex items-start space-x-3 p-3 rounded-xl border transition-all cursor-pointer ${
                  rerunMode === 'redial_new'
                    ? 'border-primary bg-primary/5 shadow-xs'
                    : 'border-border hover:bg-muted/40'
                }`}
                onClick={() => setRerunMode('redial_new')}
              >
                <RadioGroupItem value="redial_new" id="opt-redial" className="mt-1" />
                <div className="flex-1">
                  <Label htmlFor="opt-redial" className="font-semibold text-xs cursor-pointer block">
                    Spin off into a New Separate Campaign
                  </Label>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Leaves this campaign untouched as completed history, and seeds a brand new child campaign with unreached leads.
                  </p>
                </div>
              </div>
            </RadioGroup>

            {/* Extra options if redial into new campaign is selected */}
            {rerunMode === 'redial_new' && (
              <div className="p-3 bg-muted/30 border rounded-lg space-y-3 mt-2 animate-in fade-in-50">
                <div className="space-y-1">
                  <Label htmlFor="new-name" className="text-xs">New Campaign Name</Label>
                  <Input
                    id="new-name"
                    value={redialName}
                    onChange={(e) => setRedialName(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1.5 pt-1">
                  <Label className="text-xs">Include contacts when last call was:</Label>
                  <div className="flex items-center gap-4 text-xs">
                    <label className="flex items-center gap-1.5 cursor-pointer">
                      <Checkbox
                        checked={redialVoicemail}
                        onCheckedChange={(c) => setRedialVoicemail(c === true)}
                      />
                      <span>Voicemail</span>
                    </label>
                    <label className="flex items-center gap-1.5 cursor-pointer">
                      <Checkbox
                        checked={redialNoAnswer}
                        onCheckedChange={(c) => setRedialNoAnswer(c === true)}
                      />
                      <span>No Answer</span>
                    </label>
                    <label className="flex items-center gap-1.5 cursor-pointer">
                      <Checkbox
                        checked={redialBusy}
                        onCheckedChange={(c) => setRedialBusy(c === true)}
                      />
                      <span>Busy</span>
                    </label>
                  </div>
                </div>
              </div>
            )}
          </div>

          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsRerunOpen(false)}
              disabled={isRerunning}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={handleExecuteRerun}
              disabled={isRerunning}
              className="bg-primary text-primary-foreground"
            >
              {isRerunning ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />
                  Starting...
                </>
              ) : (
                'Start Re-run'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Stop Campaign Confirmation Dialog */}
      <Dialog open={isStopOpen} onOpenChange={setIsStopOpen}>
        <DialogContent className="sm:max-w-[420px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-destructive">
              <StopCircle className="h-5 w-5" />
              Stop Campaign?
            </DialogTitle>
            <DialogDescription>
              Are you sure you want to stop <strong>{campaignName}</strong>?
            </DialogDescription>
          </DialogHeader>

          <div className="py-2 text-xs text-muted-foreground space-y-2">
            <p>
              Stopping will cancel any remaining calls in the dispatch queue and transition the campaign state to <strong>Completed</strong>.
            </p>
            <p>
              Calls currently in progress will finish naturally. You can re-run or resume remaining leads later whenever you wish.
            </p>
          </div>

          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsStopOpen(false)}
              disabled={isStopping}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={handleExecuteStop}
              disabled={isStopping}
            >
              {isStopping ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />
                  Stopping...
                </>
              ) : (
                'Stop Campaign'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
