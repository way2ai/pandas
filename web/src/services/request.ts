import { useAuthStore } from "@/stores/authStore";

// 1. 定义后端统一返回的 JSON 结构
// unknown 作为默认类型，必须要做类型收窄、类型判断之后才能使用。
interface ApiResponse<T = unknown> {
  code: number;
  message: string;
  data: T;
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
    throw new Error(`请求失败 （HTTP ${response.status}）`);
  }

  const res: ApiResponse<T> = await response.json();

  if (res.code !== 0) {
    if (res.code === 401) {
      useAuthStore.getState().logout();
    }
    throw new Error(res.message || "处理失败");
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
