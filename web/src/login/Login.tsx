import './Login.css'

export default function Login() {
    return (
        <div className="login">
            <div className="login-form">
                <p className='login-header'>登录</p>
                <input className='login-input-user' type="text" placeholder='邮箱'/>
                <input className='login-input-pwd' type="password" placeholder='密码'/>
                <input className='login-input-code' type="text" placeholder='验证码' />
                <button className='login-get-code'>点击获取验证码</button>
                <button className='login-button'>登录</button>
            </div>
        </div>
    )
}