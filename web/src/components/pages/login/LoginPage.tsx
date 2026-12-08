// **端网页登录：不要用 sha256 签名，优先 RSA 加密密码 + 验证码 + 限流；
// 内部后台登录，想加可以加，但别指望它防逆向爆破。**

import { http } from "@/services/request";
import JSEncrypt from "jsencrypt";
import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router";

import "./LoginPage.css";

import { useAuthStore } from "@/stores/authStore";

interface LoginResult {
  token: string;
  user: { id: string; name: string; email: string };
}

interface PublicKeyResult {
  publicKey: string;
}

export default function Login() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [verifyCode, setVerifyCode] = useState("");

  const [countdown, setCountdown] = useState(0); // 倒计时
  const [isLoggingIn, setIsLoggingIn] = useState(false); // 防止重复点击

  const [publicKey, setPublicKey] = useState("");

  useEffect(() => {
    let ignore = false; // 当前轮次的专属开关

    const fetchPublicKey = async (): Promise<void> => {
      try {
        const data = await http.get<PublicKeyResult>("/auth/publicKey");
        if (!ignore) setPublicKey(data.publicKey);
      } catch (error) {
        alert(error instanceof Error ? error.message : "网络异常，清重试");
      }
    };
    fetchPublicKey();
    return () => {
      ignore = true;
    };
  }, []);

  // useEffect 处理倒计时，组件卸载时清除定时器，防止内存泄漏
  const isCounting = countdown > 0;
  useEffect(() => {
    if (!isCounting) return;

    const timer = setInterval(() => {
      setCountdown((prev) => prev - 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [isCounting]);

  const handleGetCode = async (): Promise<void> => {
    if (!email.trim()) {
      alert("请输入邮箱");
      return;
    }

    try {
      await http.post("/auth/getCode", { email });
      alert("验证码已发送，清查收邮箱");
      setCountdown(60);
    } catch (error) {
      // TS 里 error 默认时 unknown，需判断一下类型
      alert(error instanceof Error ? error.message : "网络异常，清重试");
    }
  };

  const handleLogin = async (e: React.SubmitEvent<HTMLFormElement>): Promise<void> => {
    // preventDefault()
    // 阻止浏览器提交表单时“刷新页面”的默认行为，把控制权交回给 React
    e.preventDefault();

    if (!email || !password || !verifyCode) {
      alert("请填写完整的登录信息");
      return;
    }

    setIsLoggingIn(true);

    try {
      const encrypt = new JSEncrypt();
      encrypt.setPublicKey(publicKey);
      const encryptedPassword = encrypt.encrypt(password);

      const data = await http.post<LoginResult>("/auth/signin", {
        email,
        password: encryptedPassword,
        verifyCode,
      });

      // 用 Zustand 更新全局用户状态
      useAuthStore.getState().login(data.token, data.user);

      // 登录成功后可以跳转到首页
      navigate("/", { replace: true });

      // 改成右边弹出提示窗口
      alert("登录成功");
    } catch (error) {
      alert(error instanceof Error ? error.message : "网络异常，清重试");
    } finally {
      setIsLoggingIn(false);
    }
  };

  return (
    <div className="login">
      <form className="login-form" onSubmit={handleLogin}>
        <p className="login-header">登录</p>
        <input
          required
          className="login-input-user"
          type="text"
          placeholder="邮箱"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <input
          className="login-input-pwd"
          type="password"
          placeholder="密码"
          value={password}
          required
          onChange={(e) => setPassword(e.target.value)}
        />
        <input
          className="login-input-code"
          type="text"
          placeholder="验证码"
          value={verifyCode}
          required
          onChange={(e) => setVerifyCode(e.target.value)}
        />
        <button
          type="button"
          className="secondary-btn login-getcode-btn"
          onClick={handleGetCode}
          disabled={isCounting}
        >
          点击获取验证码 {isCounting && `(${countdown}s)`}
        </button>
        <button type="submit" className="primary-btn login-btn" disabled={isLoggingIn}>
          登录
        </button>
      </form>
    </div>
  );
}
