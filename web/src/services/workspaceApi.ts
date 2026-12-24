import { http } from "@/services/request";
import type { WorkspaceSummary } from "@/stores/authStore";

export interface WorkspaceListResult {
  currentWorkspaceId: string | null;
  items: WorkspaceSummary[];
}

export interface WorkspaceMemberItem {
  userId: string;
  email: string;
  name: string;
  role: string;
  joinedAt: string;
}

export interface InvitationCreateResult {
  id: string;
  workspaceId: string;
  email: string;
  role: string;
  inviteToken: string;
  expiresAt: string;
  isRegistered: boolean;
}

export interface PendingInvitationItem {
  id: string;
  workspaceId: string;
  workspaceName: string;
  role: string;
  inviterEmail: string;
  expiresAt: string;
}

export interface InvitationPreviewResult {
  workspaceName: string;
  email: string;
  role: string;
  isRegistered: boolean;
  expiresAt: string;
}

export const workspaceApi = {
  /** 获取当前用户所属的工作空间列表与最近活跃空间 ID */
  list: () => http.get<WorkspaceListResult>("/workspaces"),

  /** 创建新工作空间 */
  create: (name: string, description?: string) =>
    http.post<WorkspaceSummary>("/workspaces", { name, description }),

  /** 切换当前工作空间（后端同步持久化到 users.last_workspace_id） */
  switchWorkspace: (workspaceId: string) =>
    http.post<WorkspaceSummary>("/workspaces/switch", { workspaceId }),

  /** 获取当前工作空间成员列表 */
  listMembers: () => http.get<WorkspaceMemberItem[]>("/workspaces/members"),

  /** 管理员发起邀请 */
  createInvitation: (email: string, role: "admin" | "member" = "member") =>
    http.post<InvitationCreateResult>("/workspaces/invitations", { email, role }),

  /** 获取发给当前用户的待接受邀请列表 */
  listPendingInvitations: () =>
    http.get<PendingInvitationItem[]>("/workspaces/invitations/pending"),

  /** 已注册用户点击接受待处理邀请 */
  acceptInvitation: (invitationId: string) =>
    http.post<WorkspaceSummary>(`/workspaces/invitations/${invitationId}/accept`),

  /** 已注册用户通过邀请令牌接受邀请 */
  acceptByToken: (inviteToken: string) =>
    http.post<WorkspaceSummary>("/workspaces/invitations/accept-by-token", { inviteToken }),

  /** 预览邀请链接（免登录） */
  previewInvitation: (token: string) =>
    http.get<InvitationPreviewResult>(
      `/workspaces/invitations/preview?token=${encodeURIComponent(token)}`
    ),
};
