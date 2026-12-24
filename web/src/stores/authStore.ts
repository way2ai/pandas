import { create } from "zustand";

export interface WorkspaceSummary {
  id: string;
  name: string;
  role: string;
  isDefault: boolean;
}

export interface User {
  id: string;
  name: string;
  email: string;
  currentWorkspaceId?: string | null;
  workspaces?: WorkspaceSummary[];
}

interface AuthStore {
  user: User | null;
  token: string | null;
  // localStorage 仅作首屏加速缓存，真实持久化在后端 users.last_workspace_id
  currentWorkspaceId: string | null;
  workspaces: WorkspaceSummary[];
  login(token: string, user: User): void;
  setWorkspaces(workspaces: WorkspaceSummary[], currentWorkspaceId?: string | null): void;
  setCurrentWorkspaceId(workspaceId: string): void;
  logout(): void;
}

const parseUser = (): User | null => {
  const user = localStorage.getItem("user");
  try {
    return user ? (JSON.parse(user) as User) : null;
  } catch (e) {
    console.error("Failed to parse user from localStorage, removing invalid entry", e);
    localStorage.removeItem("user");
    return null;
  }
};

const initialUser = parseUser();

export const useAuthStore = create<AuthStore>((set, get) => {
  return {
    user: initialUser,
    token: localStorage.getItem("token") || null,
    currentWorkspaceId:
      localStorage.getItem("currentWorkspaceId") ||
      initialUser?.currentWorkspaceId ||
      initialUser?.workspaces?.[0]?.id ||
      null,
    workspaces: initialUser?.workspaces || [],

    login(token: string, user: User) {
      const workspaces = user.workspaces || [];
      const currentWorkspaceId = user.currentWorkspaceId || workspaces[0]?.id || null;
      set({ token, user, workspaces, currentWorkspaceId });
      localStorage.setItem("token", token);
      localStorage.setItem("user", JSON.stringify(user));
      if (currentWorkspaceId) {
        localStorage.setItem("currentWorkspaceId", currentWorkspaceId);
      } else {
        localStorage.removeItem("currentWorkspaceId");
      }
    },

    setWorkspaces(workspaces: WorkspaceSummary[], currentWorkspaceId?: string | null) {
      const nextId =
        currentWorkspaceId !== undefined
          ? currentWorkspaceId
          : get().currentWorkspaceId || workspaces[0]?.id || null;
      const currentUser = get().user;
      const nextUser = currentUser
        ? { ...currentUser, workspaces, currentWorkspaceId: nextId }
        : null;
      set({ workspaces, currentWorkspaceId: nextId, user: nextUser });
      if (nextUser) {
        localStorage.setItem("user", JSON.stringify(nextUser));
      }
      if (nextId) {
        localStorage.setItem("currentWorkspaceId", nextId);
      }
    },

    setCurrentWorkspaceId(workspaceId: string) {
      const currentUser = get().user;
      const nextUser = currentUser ? { ...currentUser, currentWorkspaceId: workspaceId } : null;
      set({ currentWorkspaceId: workspaceId, user: nextUser });
      localStorage.setItem("currentWorkspaceId", workspaceId);
      if (nextUser) {
        localStorage.setItem("user", JSON.stringify(nextUser));
      }
    },

    logout() {
      set({ token: null, user: null, currentWorkspaceId: null, workspaces: [] });
      localStorage.removeItem("token");
      localStorage.removeItem("user");
      localStorage.removeItem("currentWorkspaceId");
    },
  };
});
