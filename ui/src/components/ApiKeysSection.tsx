"use client";

import { Copy, Eye, EyeOff, Key, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
  archiveApiKeyApiV1UserApiKeysApiKeyIdDelete,
  archiveServiceKeyApiV1UserServiceKeysServiceKeyIdDelete,
  createApiKeyApiV1UserApiKeysPost,
  createServiceKeyApiV1UserServiceKeysPost,
  getApiKeysApiV1UserApiKeysGet,
  getServiceKeysApiV1UserServiceKeysGet,
  reactivateApiKeyApiV1UserApiKeysApiKeyIdReactivatePut,
} from "@/client/sdk.gen";
import type {
  ApiKeyResponse,
  CreateApiKeyResponse,
  CreateServiceKeyResponse,
  ServiceKeyResponse,
} from "@/client/types.gen";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useAppConfig } from "@/context/AppConfigContext";
import { useOrganizationTimezone } from "@/hooks/useOrganizationTimezone";
import { useAuth } from "@/lib/auth";
import { copyTextToClipboard } from "@/lib/clipboard";
import { formatDateTime } from "@/lib/dateTime";

export function ApiKeysSection() {
  const { user, getAccessToken, loading } = useAuth();
  const { config } = useAppConfig();
  const organizationTimezone = useOrganizationTimezone();
  const isOSS = config?.deploymentMode === "oss";

  const [apiKeys, setApiKeys] = useState<ApiKeyResponse[]>([]);
  const [serviceKeys, setServiceKeys] = useState<ServiceKeyResponse[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isServiceKeysLoading, setIsServiceKeysLoading] = useState(true);
  const [showArchived, setShowArchived] = useState(false);
  const [showServiceArchived, setShowServiceArchived] = useState(false);
  const [isCreateDialogOpen, setIsCreateDialogOpen] = useState(false);
  const [isCreateServiceDialogOpen, setIsCreateServiceDialogOpen] = useState(false);
  const [newKeyName, setNewKeyName] = useState("");
  const [newServiceKeyName, setNewServiceKeyName] = useState("");
  const [createdKey, setCreatedKey] = useState<CreateApiKeyResponse | null>(null);
  const [createdServiceKey, setCreatedServiceKey] = useState<CreateServiceKeyResponse | null>(null);
  const [showCreatedKeyDialog, setShowCreatedKeyDialog] = useState(false);
  const [showCreatedServiceKeyDialog, setShowCreatedServiceKeyDialog] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchApiKeys = useCallback(async () => {
    if (loading || !user) return;

    try {
      setIsLoading(true);
      setError(null);
      const accessToken = await getAccessToken();

      const response = await getApiKeysApiV1UserApiKeysGet({
        query: {
          include_archived: showArchived,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setApiKeys(response.data);
      }
    } catch (err) {
      setError("Failed to fetch API keys");
      console.error("Error fetching API keys:", err);
    } finally {
      setIsLoading(false);
    }
  }, [loading, user, getAccessToken, showArchived]);

  const fetchServiceKeys = useCallback(async () => {
    if (loading || !user) return;

    try {
      setIsServiceKeysLoading(true);
      setError(null);
      const accessToken = await getAccessToken();

      const response = await getServiceKeysApiV1UserServiceKeysGet({
        query: {
          include_archived: showServiceArchived,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setServiceKeys(response.data);
      }
    } catch (err) {
      setError("Failed to fetch service keys");
      console.error("Error fetching service keys:", err);
    } finally {
      setIsServiceKeysLoading(false);
    }
  }, [loading, user, getAccessToken, showServiceArchived]);

  useEffect(() => {
    fetchApiKeys();
  }, [fetchApiKeys]);

  useEffect(() => {
    fetchServiceKeys();
  }, [fetchServiceKeys]);

  const handleCreateKey = async () => {
    if (!newKeyName.trim()) {
      setError("Please enter a name for the API key");
      return;
    }

    try {
      setError(null);
      const accessToken = await getAccessToken();

      const response = await createApiKeyApiV1UserApiKeysPost({
        body: {
          name: newKeyName,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCreatedKey(response.data);
        setIsCreateDialogOpen(false);
        setShowCreatedKeyDialog(true);
        setNewKeyName("");
        fetchApiKeys();
      }
    } catch (err) {
      setError("Failed to create API key");
      console.error("Error creating API key:", err);
    }
  };

  const handleCreateServiceKey = async () => {
    if (!newServiceKeyName.trim()) {
      setError("Please enter a name for the service key");
      return;
    }

    try {
      setError(null);
      const accessToken = await getAccessToken();

      const response = await createServiceKeyApiV1UserServiceKeysPost({
        body: {
          name: newServiceKeyName,
          expires_in_days: 90,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCreatedServiceKey(response.data);
        setIsCreateServiceDialogOpen(false);
        setShowCreatedServiceKeyDialog(true);
        setNewServiceKeyName("");
        fetchServiceKeys();
      }
    } catch (err) {
      setError("Failed to create service key");
      console.error("Error creating service key:", err);
    }
  };

  const handleArchiveKey = async (keyId: number) => {
    try {
      setError(null);
      const accessToken = await getAccessToken();

      await archiveApiKeyApiV1UserApiKeysApiKeyIdDelete({
        path: {
          api_key_id: keyId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      fetchApiKeys();
    } catch (err) {
      setError("Failed to archive API key");
      console.error("Error archiving API key:", err);
    }
  };

  const handleArchiveServiceKey = async (keyId: string) => {
    try {
      setError(null);
      const accessToken = await getAccessToken();

      await archiveServiceKeyApiV1UserServiceKeysServiceKeyIdDelete({
        path: {
          service_key_id: keyId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      fetchServiceKeys();
    } catch (err) {
      setError("Failed to archive service key");
      console.error("Error archiving service key:", err);
    }
  };

  const handleReactivateKey = async (keyId: number) => {
    try {
      setError(null);
      const accessToken = await getAccessToken();

      await reactivateApiKeyApiV1UserApiKeysApiKeyIdReactivatePut({
        path: {
          api_key_id: keyId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      fetchApiKeys();
    } catch (err) {
      setError("Failed to reactivate API key");
      console.error("Error reactivating API key:", err);
    }
  };

  const copyToClipboard = async (text: string) => {
    try {
      await copyTextToClipboard(text);
      toast.success("Key copied to clipboard");
    } catch (err) {
      console.error("Failed to copy to clipboard:", err);
      toast.error("Failed to copy key");
    }
  };

  const formatDate = (dateString: string | null) => {
    if (!dateString) return "Never";
    return formatDateTime(dateString, organizationTimezone);
  };

  const activeServiceKeys = serviceKeys.filter((key) => !key.archived_at);
  const canCreateServiceKey = !isOSS || activeServiceKeys.length === 0;
  const showServiceKeyArchiveControls = !isOSS;

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-4 bg-destructive/10 border border-destructive/20 rounded-lg text-destructive text-sm">
          {error}
        </div>
      )}

      {/* Organization API Keys */}
      <Card className="border border-zinc-200 dark:border-zinc-800">
        <CardHeader>
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <CardTitle>Organization API Keys</CardTitle>
              <CardDescription>
                API keys to access 42voice REST APIs and MCP integrations programmatically
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setShowArchived(!showArchived)}
                className="h-8 text-xs"
              >
                {showArchived ? (
                  <Eye className="w-3.5 h-3.5 mr-1.5" />
                ) : (
                  <EyeOff className="w-3.5 h-3.5 mr-1.5" />
                )}
                {showArchived ? "Hide" : "Show"} Archived
              </Button>
              <Button
                onClick={() => setIsCreateDialogOpen(true)}
                size="sm"
                className="h-8 text-xs gap-1.5"
              >
                <Plus className="w-3.5 h-3.5" />
                Create New Key
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <div className="space-y-3">
              {[1, 2].map((i) => (
                <div
                  key={i}
                  className="flex items-center justify-between p-4 border rounded-lg"
                >
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-32" />
                    <Skeleton className="h-3 w-24" />
                  </div>
                  <Skeleton className="h-8 w-20" />
                </div>
              ))}
            </div>
          ) : apiKeys.length === 0 ? (
            <div className="text-center py-8">
              <Key className="w-10 h-10 text-muted-foreground mx-auto mb-3 opacity-50" />
              <p className="text-sm text-muted-foreground mb-3">No API keys found</p>
              <Button size="sm" onClick={() => setIsCreateDialogOpen(true)}>
                Create Your First API Key
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              {apiKeys.map((key) => (
                <div
                  key={key.id}
                  className={`flex items-center justify-between p-3.5 border border-zinc-200 dark:border-zinc-800 rounded-md ${
                    key.archived_at ? "bg-muted/50 opacity-60" : "bg-card"
                  }`}
                >
                  <div className="flex-1 min-w-0 pr-4">
                    <div className="flex items-center gap-2 mb-1">
                      <span className="font-medium text-sm truncate">{key.name}</span>
                      {key.archived_at ? (
                        <Badge variant="secondary" className="text-[10px]">Archived</Badge>
                      ) : key.is_active ? (
                        <Badge variant="default" className="text-[10px]">Active</Badge>
                      ) : (
                        <Badge variant="destructive" className="text-[10px]">Inactive</Badge>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <span className="font-mono bg-muted px-1.5 py-0.5 rounded">
                        {key.key_prefix}...
                      </span>
                      <span className="text-[11px] text-muted-foreground/70">
                        (Full key hidden)
                      </span>
                      <span>•</span>
                      <span className="text-[11px]">
                        Created: {formatDate(key.created_at)}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {key.archived_at ? (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleReactivateKey(key.id)}
                        className="h-8 text-xs"
                      >
                        <RefreshCw className="w-3.5 h-3.5 mr-1" />
                        Reactivate
                      </Button>
                    ) : (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleArchiveKey(key.id)}
                        className="h-8 w-8 p-0 text-destructive hover:text-destructive/90"
                      >
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* 42Voice Service Keys */}
      <Card className="border border-zinc-200 dark:border-zinc-800">
        <CardHeader>
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <CardTitle>AI Service Keys</CardTitle>
              <CardDescription>
                Manage service keys for accessing voice AI models (LLM, TTS, STT)
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              {showServiceKeyArchiveControls && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setShowServiceArchived(!showServiceArchived)}
                  className="h-8 text-xs"
                >
                  {showServiceArchived ? (
                    <Eye className="w-3.5 h-3.5 mr-1.5" />
                  ) : (
                    <EyeOff className="w-3.5 h-3.5 mr-1.5" />
                  )}
                  {showServiceArchived ? "Hide" : "Show"} Archived
                </Button>
              )}
              {canCreateServiceKey ? (
                <Button
                  onClick={() => setIsCreateServiceDialogOpen(true)}
                  size="sm"
                  className="h-8 text-xs gap-1.5"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Create Service Key
                </Button>
              ) : (
                <span className="text-xs text-muted-foreground">
                  Limit reached for self-hosted instances
                </span>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {isServiceKeysLoading ? (
            <div className="space-y-3">
              {[1, 2].map((i) => (
                <div
                  key={i}
                  className="flex items-center justify-between p-4 border rounded-lg"
                >
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-32" />
                    <Skeleton className="h-3 w-24" />
                  </div>
                  <Skeleton className="h-8 w-20" />
                </div>
              ))}
            </div>
          ) : serviceKeys.length === 0 ? (
            <div className="text-center py-8">
              <Key className="w-10 h-10 text-muted-foreground mx-auto mb-3 opacity-50" />
              <p className="text-sm text-muted-foreground mb-3">No service keys configured</p>
              {canCreateServiceKey && (
                <Button size="sm" onClick={() => setIsCreateServiceDialogOpen(true)}>
                  Create Your First Service Key
                </Button>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {serviceKeys.map((key) => (
                <div
                  key={key.id}
                  className={`flex items-center justify-between p-3.5 border border-zinc-200 dark:border-zinc-800 rounded-md ${
                    key.archived_at ? "bg-muted/50 opacity-60" : "bg-card"
                  }`}
                >
                  <div className="flex-1 min-w-0 pr-4">
                    <div className="flex items-center gap-2 mb-1">
                      <span className="font-medium text-sm truncate">{key.name}</span>
                      {key.archived_at ? (
                        <Badge variant="secondary" className="text-[10px]">Archived</Badge>
                      ) : key.is_active ? (
                        <Badge variant="default" className="text-[10px]">Active</Badge>
                      ) : (
                        <Badge variant="destructive" className="text-[10px]">Inactive</Badge>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <span className="font-mono bg-muted px-1.5 py-0.5 rounded">
                        {key.key_prefix}...
                      </span>
                      <span className="text-[11px] text-muted-foreground/70">
                        (Full key hidden)
                      </span>
                      <span>•</span>
                      <span className="text-[11px]">
                        Created: {formatDate(key.created_at)}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {!key.archived_at && showServiceKeyArchiveControls && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleArchiveServiceKey(String(key.id))}
                        className="h-8 w-8 p-0 text-destructive hover:text-destructive/90"
                      >
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Security Note */}
      <div className="p-3.5 bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-md">
        <p className="text-xs text-zinc-600 dark:text-zinc-400">
          <strong className="text-foreground">Security Note:</strong> Keep your API keys and service credentials secure. Never share them publicly or commit them to source control repositories.
        </p>
      </div>

      {/* Create API Key Dialog */}
      <Dialog open={isCreateDialogOpen} onOpenChange={setIsCreateDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create New API Key</DialogTitle>
            <DialogDescription>
              Enter a descriptive name to identify where this key is being used.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-4">
            <div className="grid gap-2">
              <Label htmlFor="name">Key Name</Label>
              <Input
                id="name"
                value={newKeyName}
                onChange={(e) => setNewKeyName(e.target.value)}
                placeholder="e.g., Production API, MCP Integration"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsCreateDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleCreateKey}>Create Key</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Show Created Key Dialog */}
      <Dialog open={showCreatedKeyDialog} onOpenChange={setShowCreatedKeyDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>API Key Created Successfully</DialogTitle>
            <DialogDescription>
              Copy your API key now. It will not be shown again!
            </DialogDescription>
          </DialogHeader>
          {createdKey && (
            <div className="space-y-4">
              <div className="p-4 bg-muted rounded-lg">
                <p className="text-xs text-muted-foreground mb-1.5">Your API Key:</p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 p-2 bg-background rounded text-xs font-mono break-all border">
                    {createdKey.api_key}
                  </code>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => copyToClipboard(createdKey.api_key)}
                  >
                    <Copy className="w-4 h-4" />
                  </Button>
                </div>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button
              onClick={() => {
                setShowCreatedKeyDialog(false);
                setCreatedKey(null);
              }}
            >
              Done
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Create Service Key Dialog */}
      <Dialog open={isCreateServiceDialogOpen} onOpenChange={setIsCreateServiceDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create New Service Key</DialogTitle>
            <DialogDescription>
              Generate a service key to connect AI models.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-4">
            <div className="grid gap-2">
              <Label htmlFor="service-name">Service Key Name</Label>
              <Input
                id="service-name"
                value={newServiceKeyName}
                onChange={(e) => setNewServiceKeyName(e.target.value)}
                placeholder="e.g., Voice Pipeline Services"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsCreateServiceDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={handleCreateServiceKey}>Create Service Key</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Show Created Service Key Dialog */}
      <Dialog open={showCreatedServiceKeyDialog} onOpenChange={setShowCreatedServiceKeyDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Service Key Created Successfully</DialogTitle>
            <DialogDescription>
              Copy your service key now. It will not be shown again!
            </DialogDescription>
          </DialogHeader>
          {createdServiceKey && (
            <div className="space-y-4">
              <div className="p-4 bg-muted rounded-lg">
                <p className="text-xs text-muted-foreground mb-1.5">Your Service Key:</p>
                <div className="flex items-center gap-2">
                  <code className="flex-1 p-2 bg-background rounded text-xs font-mono break-all border">
                    {createdServiceKey.service_key}
                  </code>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => copyToClipboard(createdServiceKey.service_key)}
                  >
                    <Copy className="w-4 h-4" />
                  </Button>
                </div>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button
              onClick={() => {
                setShowCreatedServiceKeyDialog(false);
                setCreatedServiceKey(null);
              }}
            >
              Done
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
