import { useAuthStore } from "@/stores/authStore";

// 1. 定义后端统一返回的 JSON 结构
// unknown 作为默认类型，必须要做类型收窄、类型判断之后才能使用。
interface ApiResponse<T = unknown> {
  code: number;
  message: string;
  data: T;
}

/**
 * 业务接口异常类（继承自原生 Error）。
 *
 * 设计思想：
 * 原生 Error 只有 message 字符串，调用方无法安全区分“网络报错”和“409 乐观锁冲突”等特定业务码。
 * 继承 Error 并挂载只读属性 code 后：
 * 1. 旧代码里的 `err instanceof Error` 与 `err.message` 100% 向后兼容；
 * 2. 需要做精确错误恢复的页面（如画布 409 冲突弹窗）可通过 `err instanceof ApiError && err.code === 409` 做类型收窄。
 */
export class ApiError extends Error {
  readonly code: number;

  /**
   * 构造业务异常实例。
   *
   * 参数:
   *   message: 后端返回的错误提示文案
   *   code: 业务错误码或 HTTP 状态码（如 401、404、409）
   */
  constructor(message: string, code: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
  }
}

export async function request<T>(url: RequestInfo | URL, options: RequestInit = {}): Promise<T> {
  // 一：请求前准备
  // 请求头
  const headers = new Headers(options.headers);
  // 1.传递 json，没补充 content-type 自动补上
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  // 注入其他请求头
  const locale = localStorage.getItem("locale") || "zh-CN";
  const timestamp = Date.now().toString();
  const { token, currentWorkspaceId } = useAuthStore.getState();
  headers.set("X-Way2ai-Locale", locale);
  headers.set("X-Way2ai-Timestamp", timestamp);
  if (token) {
    headers.set("X-Way2ai-Authorization", `Bearer ${token}`);
  }
  // 自动注入当前工作空间 ID，供后端入口依赖 get_current_workspace 校验成员归属
  if (currentWorkspaceId && !headers.has("X-Way2ai-Workspace-Id")) {
    headers.set("X-Way2ai-Workspace-Id", currentWorkspaceId);
  }

  // 二：发送请求
  // 记住 fetch 的两个坑：
  // 1. 要 await 两次：第一次 await fetch(...) 拿到的是响应头（信封），
  // 第二次 await res.json() 才是拆开信封读取里面的 JSON 数据。
  // 2. 404 / 500 不进 catch：只有断网或跨域失败才会进 catch，服务器返回 500 错误码时 res.ok 是 false，
  // 需要手动 if (!res.ok) throw new Error(...)。
  const response = await fetch(`/api${url}`, {
    ...options,
    headers,
  });

  // 三：处理请求
  if (!response.ok) {
    if (response.status === 401) {
      // TODO：无感刷新 token 并二次请求

      useAuthStore.getState().logout();
    }
    throw new ApiError(`请求失败 （HTTP ${response.status}）`, response.status);
  }

  const res: ApiResponse<T> = await response.json();

  if (res.code !== 0) {
    if (res.code === 401) {
      useAuthStore.getState().logout();
    }
    throw new ApiError(res.message || "处理失败", res.code);
  }

  // 只返回有用的数据
  return res.data;
}

export const http = {
  get: <T>(url: string) => request<T>(url, { method: "GET" }),

  post: <T>(url: string, data?: unknown) => {
    return request<T>(url, {
      method: "POST",
      body: data ? JSON.stringify(data) : undefined,
    });
  },

  put: <T>(url: string, data?: unknown) => {
    return request<T>(url, {
      method: "PUT",
      body: data ? JSON.stringify(data) : undefined,
    });
  },

  patch: <T>(url: string, data?: unknown) => {
    return request<T>(url, {
      method: "PATCH",
      body: data ? JSON.stringify(data) : undefined,
    });
  },

  delete: <T>(url: string) => {
    return request<T>(url, {
      method: "DELETE",
    });
  },
};
