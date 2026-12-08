import { create } from "zustand";

interface User {
  id: string;
  name: string;
  email: string;
}

interface AuthStore {
  user: User | null;
  token: string | null;
  login(token: string, user: User): void;
  logout(): void;
}

const parseUser = () => {
  const user = localStorage.getItem("user");
  try {
    return user ? JSON.parse(user) : null;
  } catch (e) {
    console.error("Failed to parse user from localStorage, removing invalid entry", e);
    localStorage.removeItem("user");
    return null;
  }
};

export const useAuthStore = create<AuthStore>((set) => {
  return {
    user: parseUser(),
    token: localStorage.getItem("token") || null,
    login(token: string, user: User) {
      set({ token: token, user: user });
      localStorage.setItem("token", token);
      localStorage.setItem("user", JSON.stringify(user));
    },
    logout() {
      set({ token: null, user: null });
      localStorage.removeItem("token");
      localStorage.removeItem("user");
    },
  };
});
