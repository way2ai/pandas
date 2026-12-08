import logo from "@/assets/react.svg";
import "./Header.css";

import { useAuthStore } from "@/stores/authStore";
import { NavLink, useNavigate } from "react-router";

interface NavItem {
  path: string;
  label: string;
}

const navItems: NavItem[] = [
  { path: "/", label: "首页" },
  { path: "/agent", label: "智能体" },
];

export default function Header() {
  const user = useAuthStore((s) => s.user);
  const navigate = useNavigate();

  const handleLogout = () => {
    useAuthStore.getState().logout();
    navigate("/signin");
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
            <span className="user-name">
              欢迎，{user.name.length > 3 ? `${user.name.slice(0, 3)}...` : user.name}
            </span>
            <button type="button" className="signout-btn" onClick={handleLogout}>
              登出
            </button>
          </div>
        ) : (
          <NavLink
            to="/signin"
            className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
          >
            登录
          </NavLink>
        )}
      </nav>
    </header>
  );
}
