import "./Header.css";
import logo from "../assets/react.svg";

import { useAuthStore } from "../store/AuthStore";
import { Link } from "react-router";

export default function Header() {
  const user = useAuthStore((s) => s.user);
  return (
    <div className="header">
      <div className="logo">
        <img src={logo}></img>
      </div>
      <div className="menu">
        <Link to="/">首页</Link>
        {!user && <Link to="/login">登录</Link>}
        {user && <p onClick={useAuthStore.getState().logout}>登出</p>}
        {user && <p>欢迎, {user.name}</p>}
      </div>
    </div>
  );
}
