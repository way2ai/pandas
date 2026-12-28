import logo from "@/assets/logo.svg";
import "./Header.css";

import { workspaceApi } from "@/services/workspaceApi";
import { useAuthStore } from "@/stores/authStore";
import { NavLink, useNavigate } from "react-router";

interface NavItem {
  path: string;
  label: string;
}

const navItems: NavItem[] = [
  { path: "/", label: "首页" },
  { path: "/workflows", label: "工作流" },
  { path: "/agent", label: "智能体" },
];

export default function Header() {
  const user = useAuthStore((s) => s.user);
  const workspaces = useAuthStore((s) => s.workspaces);
  const currentWorkspaceId = useAuthStore((s) => s.currentWorkspaceId);
  const navigate = useNavigate();

  const handleLogout = () => {
    useAuthStore.getState().logout();
    navigate("/signin");
  };

  const handleSwitchWorkspace = async (nextWorkspaceId: string) => {
    if (!nextWorkspaceId || nextWorkspaceId === currentWorkspaceId) return;
    try {
      await workspaceApi.switchWorkspace(nextWorkspaceId);
      useAuthStore.getState().setCurrentWorkspaceId(nextWorkspaceId);
      // 切换空间后刷新当前页面数据，避免页面残留上一个空间的缓存状态
      window.location.reload();
    } catch (err) {
      console.error("切换工作空间失败:", err);
    }
  };

  return (
    <header className="header">
      <div className="logo">
        <img src={logo} alt="Logo" />
        <span>Pandas</span>
      </div>
      <nav className="menu">
        {navItems.map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
          >
            {item.label}
          </NavLink>
        ))}

        {user ? (
          <div className="user-area">
            {workspaces.length > 0 && (
              <select
                aria-label="切换工作空间"
                value={currentWorkspaceId || ""}
                onChange={(e) => handleSwitchWorkspace(e.target.value)}
              >
                {workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id}>
                    {ws.name} ({ws.role})
                  </option>
                ))}
              </select>
            )}
            <span className="user-name">
              欢迎，{user.name.length > 3 ? `${user.name.slice(0, 3)}...` : user.name}
            </span>
            <button type="button" className="signout-btn" onClick={handleLogout}>
              登出
            </button>
          </div>
        ) : (
          <div className="user-area">
            <NavLink
              to="/signin"
              className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
            >
              登录
            </NavLink>
            <NavLink
              to="/signup"
              className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
            >
              注册
            </NavLink>
          </div>
        )}
      </nav>
    </header>
  );
}
