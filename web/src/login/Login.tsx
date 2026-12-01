// **端网页登录：不要用 sha256 签名，优先 RSA 加密密码 + 验证码 + 限流；
// 内部后台登录，想加可以加，但别指望它防逆向爆破。**

import { useEffect, useState } from 'react';
import CryptoJS from 'crypto-js';
import { http } from '../utils/request';

import './Login.css'

interface LoginResult {
    token: string;
    user: { id: string; name: string};
}

export default function Login() {
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [verifyCode, setVerifyCode] = useState('');

    const [countdown, setCountdown] = useState(0); // 倒计时
    const [isLoggingIn, setIsLoggingIn] = useState(false); // 防止重复点击

    // useEffect 处理倒计时，组件卸载时清除定时器，防止内存泄漏
    useEffect(() => {
        if (countdown <= 0) return;

        const timer = setInterval(() => {
            setCountdown(prev => prev - 1);
        }, 1000);
        return () => clearInterval(timer);
    }, [countdown]);

    const handleGetCode = async (): Promise<void> => {
        if (!email.trim()) {
            alert('请输入邮箱');
            return;
        }

        try {
            await http.post('/auth/getCode', { email });
            alert('验证码已发送，清查收邮箱');
            setCountdown(60);
        } catch (error) {
            // TS 里 error 默认时 unknown，需判断一下类型
            alert(error instanceof Error ? error.message : '网络异常，清重试');
        }
    }

    const handleLogin = async (): Promise<void> => {
        if (!email || !password || !verifyCode) {
            alert('请填写完整的登录信息');
            return;
        }

        setIsLoggingIn(true);

        try {
            // TODO: 实现密码加密逻辑，比如 crypto-js 对密码作 SHA256/MD5/其他加密
            const encryptedPassword = password;
            const timestamp = Date.now();

            const data = await http.post<LoginResult>('/api/auth/login', {
                    email,
                    password: encryptedPassword,
                    verifyCode,
                    timestamp,
                    // sign,
                });

            localStorage.setItem('token', data.token);
            localStorage.setItem('user', JSON.stringify(data.user));

            // TODO: 如果用了 Zustand / Context，可以在这里更新全局用户状态
            // setUser(res.data.user); // 更新全局用户状态

            // TODO：登录成功后可以跳转到首页或其他页面
            // navigate('/home'); // 假设登录成功后跳转到首页

            alert('登录成功');
        } catch (error) {
            alert(error instanceof Error ? error.message : '网络异常，清重试');
        } finally {
            setIsLoggingIn(false);
        }
    }

    return (
        <div className="login">
            <div className="login-form">
                <p className='login-header'>登录</p>
                <input
                    className='login-input-user'
                    type="text"
                    placeholder='邮箱'
                    value={email}
                    onChange={e => setEmail(e.target.value)}
                />
                <input
                    className='login-input-pwd'
                    type="password"
                    placeholder='密码'
                    value={password}
                    required
                    onChange={e => setPassword(e.target.value)}
                />
                <input
                    className='login-input-code'
                    type="email"
                    placeholder='验证码'
                    value={verifyCode}
                    required
                    onChange={e => setVerifyCode(e.target.value)}
                />
                <button className='login-get-code' onClick={handleGetCode} disabled={countdown > 0}>点击获取验证码</button>
                <button className='login-button' onClick={handleLogin} disabled={isLoggingIn}>登录</button>
            </div>
        </div>
    )
}