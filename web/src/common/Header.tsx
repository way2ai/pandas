import './Header.css'
import logo from '../assets/react.svg'

export default function Header() {
    return (
        <div className="header">
            <div className='logo'>
                <img src={logo}></img>
            </div>
            <div className='menu'>
                <p>首页</p>
                <p>联系</p>
                <p>登录/注册</p>
            </div>
        </div>
    )
}