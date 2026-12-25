import { http } from "@/services/request";
import type { User } from "@/stores/authStore";

export interface PublicKeyResult {
  publicKey: string;
}

export interface AuthPayload {
  email: string;
  password: string;
  verifyCode: string;
  inviteToken?: string;
}

export interface LoginResult {
  token: string;
  user: User;
}

export const authApi = {
  /** 获取 RSA 公钥，用于前端加密密码 */
  getPublicKey: () => http.get<PublicKeyResult>("/auth/publicKey"),

  /** 发送邮箱验证码（开发环境固定为 123 并写入 Redis） */
  getCode: (email: string) => http.post<null>("/auth/getCode", { email }),

  /** 登录接口 */
  signin: (payload: AuthPayload) => http.post<LoginResult>("/auth/signin", payload),

  /** 注册接口（自动创建个人默认空间，若携带 inviteToken 则同时加入被邀请空间） */
  signup: (payload: AuthPayload) => http.post<LoginResult>("/auth/signup", payload),

  /** 获取当前登录用户信息（含 currentWorkspaceId 和 workspaces 列表） */
  me: () => http.get<User>("/auth/me"),
};
