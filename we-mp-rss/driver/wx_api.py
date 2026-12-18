"""
微信公众平台API登录模块
基于 https://github.com/wechat-article/wechat-article-exporter 项目实现
提供二维码登录、token管理、cookie管理等功能
"""
from ast import Call
import os
# import traceback
import re
import time
import json
import base64
from urllib import response
from attr import s
import requests
from typing import Optional, Dict, Any, Callable
from threading import Lock, Timer
from PIL import Image
from io import BytesIO


from sqlalchemy import true

from core.print import print_warning,print_success,print_error
from .token import get as get_token,set_token
import psutil
import logging
# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class WeChatAPI:
    """微信公众平台API登录类"""
    
    def __init__(self):
        self.base_url = "https://mp.weixin.qq.com"
        self.login_url = f"{self.base_url}/"
        self.home_url = f"{self.base_url}/cgi-bin/home"
        # 状态管理
        self._islogin = False
        self.is_logged_in = False
        # 显式登录状态机，与二维码文件存在性解耦，消除"删文件即失效"误判
        # 取值: idle / waiting / scanned / success / failed / expired
        self._auth_state = "idle"
        self.qr_code_path = os.path.abspath("static/wx_qrcode.png")
        # 对外二维码 URL 必须是站点相对路径（前端 <img src> 与状态轮询都用它），
        # qr_code_path 才是服务器文件系统绝对路径，两者不能混用
        self.wx_login_url = "static/wx_qrcode.png"
        self.lock_file_path = "data/lock.lock"
        # 线程安全（单例仅创建一次，避免轮询链持有失效的锁实例）
        self._lock = Lock()
        # 登录会话代数：每次重新发起授权自增，使旧的轮询链(闭包)能自我退出
        self._session_gen = 0
        # 当前轮询 Timer 引用，便于新会话取消旧链
        self._login_timer = None
        # 二维码会话 uuid（来自 start_login，getqrcode/ask 需保持同一会话）
        self.qr_uuid = None
        # 扫码确认后微信下发的登录落地链接（须真实访问才能建立登录会话）
        self._login_redirect_url: Optional[str] = None
        # 登录成功处理防重入标记（多条轮询链并发检测到确认时仅处理一次）
        self._success_processing = False

        # 确保静态目录存在
        os.makedirs(os.path.dirname(self.qr_code_path), exist_ok=True)

        self._reset_login_session(generate_fingerprint=True)

        # 回调函数
        self.login_callback: Optional[Callable] = None
        self.notice_callback = None

    def _init_session_headers(self):
        """设置浏览器请求头（每次新建 session 后调用）。"""
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Referer': 'https://mp.weixin.qq.com/'
        })

    def _reset_login_session(self, generate_fingerprint: bool = False):
        """重置登录会话：终止旧轮询链、清空登录态、复用同一个 Lock 与二维码路径。

        关键修复：原先每次 get_qr_code 都调用 self.__init__() 重建整个单例，
        导致 fingerprint / uuid 被重置、旧轮询链并发运行。现在只清理登录态，
        并保持全程固定的 fingerprint（写入会话 cookie，与浏览器行为一致）。
        """
        # 终止旧轮询链（闭包会通过 _session_gen 校验自我退出）
        self._session_gen += 1
        if self._login_timer is not None:
            try:
                self._login_timer.cancel()
            except Exception:
                pass
            self._login_timer = None

        self._islogin = False
        self.is_logged_in = False
        self._auth_state = "idle"
        self.token = None
        self.cookies: Optional[Dict[str, str]] = {}
        self.cookies_dict = []
        self.qr_uuid = None
        self._login_redirect_url = None
        self._success_processing = False

        # 新建会话以隔离上一次登录的 cookie，但保留请求头
        self.session = requests.Session()
        self._init_session_headers()

        if generate_fingerprint or not getattr(self, "fingerprint", None):
            self.fingerprint = self._generate_uuid()
        # 全程固定 fingerprint，写入会话 cookie（微信以 fingerprint 关联扫码会话）
        try:
            self.session.cookies.set("fingerprint", self.fingerprint)
        except Exception:
            pass
     
    def get_qr_code(self, callback: Optional[Callable] = None, notice: Optional[Callable] = None) -> Dict[str, Any]:
        """
        获取登录二维码
        
        Args:
            callback: 登录成功后的回调函数
            notice: 通知回调函数

        Returns:
            包含二维码信息的字典
        """
        # 不再调用 self.__init__() 重建单例，改为有界重置（终止旧轮询链、清空登录态）
        self._reset_login_session()
        if self.check_lock():
            print_warning("微信公众平台登录脚本正在运行，请勿重复运行")
            return {
                'code': None,
                'is_exists': False,
                'msg': '微信公众平台登录脚本正在运行，请勿重复运行'
            }
        with self._lock:
            self.login_callback = callback
            self.notice_callback = notice
            
            try:
                # 获取登录页面
                response = self.session.get(self.login_url)
                response.raise_for_status()
                
                # 解析页面获取二维码相关信息
                qr_info = self._extract_qr_info(response.text)
                
                if qr_info:
                    # 生成二维码图片
                    self._generate_qr_image(qr_info['qr_url'])
                    self.set_lock()
                    # 启动登录状态检查
                    self._start_login_check(qr_info['uuid'])
                    if  self.notice_callback is not None:
                        self.notice_callback()
                    return {
                        'code': f"/{self.wx_login_url}?t={int(time.time())}",
                        'is_exists': os.path.exists(self.qr_code_path),
                        'uuid': qr_info['uuid'],
                        'msg': '请使用微信扫描二维码登录'
                    }
                else:
                    return {
                        'code': None,
                        'is_exists': False,
                        'msg': '获取二维码失败'
                    }
                    
            except Exception as e:
                logger.error(f"获取二维码失败: {str(e)}")
                return {
                    'code': None,
                    'is_exists': False,
                    'msg': f'获取二维码失败: {str(e)}'
                }

    def _extract_qr_info(self, html_content: str) -> Optional[Dict[str, str]]:
        """
        从HTML内容中提取二维码信息
        
        Args:
            html_content: 登录页面HTML内容
            
        Returns:
            包含二维码URL和UUID的字典
        """
        try:
            # 使用更灵活的正则表达式匹配二维码URL和UUID
            import re
            
            # 查找二维码URL
            qr_pattern = r'(https?:\/\/mp\.weixin\.qq\.com\/cgi-bin\/loginqrcode\?action=getqrcode&param=\d+)'
            qr_match = re.search(qr_pattern, html_content)
            
            # 查找UUID
            uuid_pattern = r'(?:"|\')uuid(?:"|\')\s*:\s*(?:"|\')([^"\']+)(?:"|\')'
            uuid_match = re.search(uuid_pattern, html_content)
            
            if qr_match and uuid_match:
                return {
                    'qr_url': qr_match.group(1),
                    'uuid': uuid_match.group(1)
                }
            
            # 如果没有找到，尝试其他方式获取
            return self._get_qr_info_api()
            
        except Exception as e:
            logger.error(f"解析二维码信息失败: {str(e)}")
            return None

    def _get_qr_info_api(self) -> Optional[Dict[str, str]]:
        """
        通过API获取二维码信息
        
        Returns:
            包含二维码URL和UUID的字典
        """
        try:
            # 首先访问登录页面，模拟浏览器打开行为
            logger.info("模拟浏览器访问登录页面...")
            login_response = self.session.get(self.login_url)
            login_response.raise_for_status()
            session = self.session
            # 设置更完整的浏览器请求头
            browser_headers = {
                'Accept': 'image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
                'Accept-Encoding': 'gzip, deflate, br',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'Cache-Control': 'no-cache',
                'Pragma': 'no-cache',
                'Sec-Fetch-Dest': 'image',
                'Sec-Fetch-Mode': 'no-cors',
                'Sec-Fetch-Site': 'same-origin',
                "Upgrade-Insecure-Requests": "1",
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': self.login_url
            }
            
            # 更新session请求头
            session.headers.update(browser_headers)
            
            # 启动登录流程获取UUID
            uuid = self.start_login()
            if not uuid:
                uuid = self._generate_uuid()
            
            # 构建二维码请求URL，模拟浏览器请求
            timestamp = int(time.time() * 1000)  # 使用毫秒时间戳
            qr_api_url = f"{self.base_url}/cgi-bin/scanloginqrcode?action=getqrcode&uuid={uuid}&random={timestamp}"
            

          
            
            logger.info(f"请求二维码: {qr_api_url}")
            logger.info(f"使用UUID: {uuid}")
            # 发送请求获取二维码
            response = session.get(qr_api_url,  allow_redirects=False)
            
            # 检查响应状态
            if response.status_code == 200:
                content_type = response.headers.get('Content-Type', '')
                
                # 检查是否返回图片
                if 'image/' in content_type:
                    # 验证图片数据有效性
                    try:
                        from PIL import Image
                        Image.open(BytesIO(response.content))
                        
                        # 保存二维码图片
                        with open(self.qr_code_path, 'wb') as f:
                            f.write(response.content)
                        
                        logger.info(f"二维码获取成功，已保存到: {self.qr_code_path}")
                        
                        return {
                            'qr_url': f"{qr_api_url}?",
                            'uuid': uuid
                        }
                        
                    except Exception as e:
                        logger.error(f"二维码图片数据无效: {str(e)}")
                        
                else:
                    logger.warning(f"响应不是图片格式: {content_type}")
                    logger.debug(f"响应内容: {response.text[:200]}...")
            
            elif response.status_code == 302:
                # 处理重定向
                redirect_url = response.headers.get('Location')
                logger.info(f"收到重定向: {redirect_url}")
                
                if redirect_url:
                    redirect_response = self.session.get(redirect_url)
                    if redirect_response.status_code == 200 and 'image/' in redirect_response.headers.get('Content-Type', ''):
                        with open(self.qr_code_path, 'wb') as f:
                            f.write(redirect_response.content)
                        
                        return {
                            'qr_url': redirect_url,
                            'uuid': uuid
                        }
            
            else:
                logger.error(f"请求失败: 状态码={response.status_code}")
                logger.debug(f"响应头: {dict(response.headers)}")
                logger.debug(f"响应内容: {response.text[:500]}...")
            
            
        except Exception as e:
            logger.error(f"API获取二维码失败: {str(e)}")
    #开始登录 
    def start_login(self):
        """
        启动登录流程：使用会话固定的 fingerprint，并记录二维码 uuid。
        """
        token = self.session.cookies.get("token", "")
        url = f"{self.base_url}/cgi-bin/bizlogin?action=startlogin"
        # 复用会话固定 fingerprint（关键修复：原先每次随机生成导致扫码会话无法关联）
        data = {
            "fingerprint": self.fingerprint,
            "token": token,
            "lang": "zh_CN",
            "f": "json",
            "ajax": "1",
            "redirect_url": f"/cgi-bin/settingpage?t=setting/index&amp;action=index&amp;token={token}&amp;lang=zh_CN",
            "login_type": "3",
        }
        response = self.session.post(url, data=data)
        # 优先使用微信响应下发的真实 uuid（注意：不要预先 set 同名假 uuid，否则会与下发值冲突）
        try:
            wx_uuid = response.cookies.get('uuid') or response.headers.get('X-UUID')
        except Exception:
            wx_uuid = None
        if not wx_uuid:
            # 回退：自己生成一个并写入会话
            wx_uuid = self._generate_uuid()
        # 保存 uuid，确保 getqrcode / ask 与本次登录使用同一会话
        self.qr_uuid = wx_uuid
        try:
            self.session.cookies.set("uuid", wx_uuid)
        except Exception:
            pass
        return wx_uuid
    
    def pre_login(self):
        """
        启动登录流程
        """
        uuid=self._generate_uuid()
        self.session.cookies.set("uuid",uuid)
        url=f"{self.base_url}/cgi-bin/bizlogin"
        params={
            "action": "prelogin",
            "fingerprint": self.fingerprint,
            "token": "",
            "lang": "zh_CN",
            "f": "json",
            "ajax": "1"
        }
        response=self.session.get(url,params=params)
          # 从响应头或Cookie中获取UUID
        uuid = response.cookies.get('uuid') or response.headers.get('X-UUID') 
        return uuid
        

    def _generate_uuid(self) -> str:
        """
        生成UUID
        
        Returns:
            UUID字符串
        """
        import uuid
        return str(uuid.uuid4()).replace('-', '')
    
    def _generate_qr_image(self, qr_url: str):
        """
        生成二维码图片
        
        Args:
            qr_url: 二维码URL
        """
        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(self.qr_code_path), exist_ok=True)
            
            # 如果是完整的URL，直接下载
            if qr_url.startswith('http'):
                response = self.session.get(qr_url)
                response.raise_for_status()
                
                with open(self.qr_code_path, 'wb') as f:
                    f.write(response.content)
            else:
                # 使用第三方 API 生成二维码，避免 tkinter 依赖
                import urllib.parse
                api_url = f"https://api.qrserver.com/v1/create-qr-code/?size=200x200&data={urllib.parse.quote(qr_url)}"
                response = self.session.get(api_url)
                response.raise_for_status()
                
                # 确保图片格式正确
                if not self.qr_code_path.lower().endswith('.png'):
                    self.qr_code_path = os.path.splitext(self.qr_code_path)[0] + '.png'
                
                # 写入文件
                with open(self.qr_code_path, 'wb') as f:
                    f.write(response.content)
                
            logger.info(f"二维码已保存到: {self.qr_code_path}")
            
        except Exception as e:
            logger.error(f"生成二维码图片失败: {str(e)}")

    def _start_login_check(self, uuid: str):
        """
        启动登录状态检查
        
        Args:
            uuid: 二维码UUID
        """
        gen = self._session_gen
        attempts = 0
        deadline = time.time() + 360  # 轮询最长 6 分钟，与前端超时一致
        with self._lock:
            self._auth_state = "waiting"

        def check_login():
            nonlocal attempts
            attempts += 1
            try:
                # 每次轮询校验会话代数，被新授权会话取代时安静退出
                status = self._check_login_status(uuid, gen)
                if status == 'stale':
                    return
                if status == 'success':
                    # 'skip' 表示另一条并发链正在处理，锁由其释放
                    if self._handle_login_success() != "skip":
                        self.release_lock()
                    return
                elif status == 'scanned':
                    # 已扫描，等待确认
                    with self._lock:
                        self._auth_state = "scanned"
                    if self.notice_callback:
                        self.notice_callback('已扫描，请在手机上确认登录')
                    timer = Timer(3.0, check_login)
                    timer.daemon = True  # 设置为守护线程，避免内存泄漏
                    timer.start()
                    return
                elif status in ('expired', 'invalid session'):
                    # 二维码过期
                    with self._lock:
                        self._auth_state = "expired"
                    self._clean_qr_code()
                    if self.notice_callback:
                        self.notice_callback('二维码已过期，请重新获取')
                    self.release_lock()
                    return
                elif status == 'failed':
                    with self._lock:
                        self._auth_state = "failed"
                    self._clean_qr_code()
                    self.release_lock()
                    return
                elif status == 'not_exists':
                    # 二维码文件尚未生成（如刚启动），继续等待，不误判为失效
                    timer = Timer(1.0, check_login)
                    timer.daemon = True  # 设置为守护线程，避免内存泄漏
                    timer.start()
                    return
                else:  # wait / waiting / error
                    # 达到轮询截止（约 6 分钟，与前端超时一致）判定过期，
                    # 防止无限轮询触发微信 freq control(200013)
                    if status != 'error' and time.time() > deadline:
                        with self._lock:
                            self._auth_state = "expired"
                        self._clean_qr_code()
                        if self.notice_callback:
                            self.notice_callback('二维码已过期，请重新获取')
                        self.release_lock()
                        return
                    # 继续检查；error 状态延长间隔，避免刷屏
                    interval = 5.0 if status == 'error' else 3.0
                    timer = Timer(interval, check_login)
                    timer.daemon = True  # 设置为守护线程，避免内存泄漏
                    timer.start()
                    return
            except Exception as e:
                logger.error(f"检查登录状态失败: {str(e)}")
                if self.notice_callback:
                    self.notice_callback('检查登录状态失败,请重试')
                if attempts >= 40:
                    # 连续异常过多，终止轮询链，避免无限请求
                    with self._lock:
                        self._auth_state = "failed"
                    self._clean_qr_code()
                    self.release_lock()
                    return
                # 出错后延长检查间隔，避免刷屏
                timer = Timer(5.0, check_login)
                timer.daemon = True
                timer.start()

        # 记录 timer 以便新会话取消旧链（闭包另通过 _session_gen 兜底）
        self._login_timer = Timer(2.0, check_login)
        self._login_timer.daemon = True  # 设置为守护线程，避免内存泄漏
        self._login_timer.start()

    def _check_login_status(self, uuid: str, gen: int) -> str:
        """
        检查登录状态

        Args:
            uuid: 二维码UUID
            gen: 发起本次轮询的会话代数（用于识别过期轮询链）

        Returns:
            登录状态: 'stale', 'not_exists', 'waiting', 'scanned', 'success',
                     'expired', 'invalid session', 'failed', 'error'
        """
        try:
            # 已被新的授权会话取代，旧轮询链自我退出
            if gen != self._session_gen:
                return "stale"
            if not os.path.exists(self.qr_code_path):
                return "not_exists"
            check_url = f"{self.base_url}/cgi-bin/scanloginqrcode"
            # 复用会话固定的 fingerprint 与 uuid（已写入 session.cookies）；
            # 与浏览器一致携带空的 token 参数，服务端才会返回 uuid/redirect_url
            params = {
                "action": "ask",
                "token": "",
                "fingerprint": self.fingerprint,
                "lang": "zh_CN",
                "f": "json",
                "ajax": 1
            }

            # 浏览器端 ask 为长轮询（服务端可保持约 25 秒），设置较长超时贴合真实行为，
            # 避免高频短轮询触发微信 freq control(200013)
            response = self.session.get(check_url, params=params, timeout=35)
            response.raise_for_status()

            # 解析响应
            if response.headers.get('content-type', '').startswith('application/json'):
                data = response.json()
                status = data.get('status', 0)
                base_ret = (data.get('base_resp') or {}).get('ret', 0)
                logger.debug(f"扫码状态轮询响应: status={status} ret={base_ret}")
                if "invalid session" in str(data):
                    return 'invalid session'
                # 微信返回业务错误，通常代表二维码已过期/失效
                if base_ret != 0:
                    return 'expired'
                if status in (1, 3):
                    with self._lock:
                        self.cookies = requests.utils.dict_from_cookiejar(self.session.cookies) if self.session.cookies else {}
                    # 保存确认时下发的 redirect_url（登录落地链接，须真实访问才能建立会话），
                    # 并从中预提取 token 兜底
                    redirect_url = data.get('redirect_url') or ''
                    with self._lock:
                        self._login_redirect_url = redirect_url or None
                        if redirect_url:
                            m = re.search(r'token=([^&\s"\'<>]+)', redirect_url)
                            if m:
                                self.token = m.group(1)
                    return 'success'  # 登录成功
                elif status in (2, 4):
                    return 'scanned'  # 已扫描，等待确认
                else:
                    return 'wait'  # 继续等待

        except Exception as e:
            logger.error(f"检查登录状态失败: {str(e)}")
            return 'error'

    def _handle_login_success(self) -> str:
        """
        处理登录成功。

        Returns:
            'ok'     本次调用已完成成功处理
            'failed' 本次调用已处理但失败
            'skip'   已有并发链在处理，跳过（不重复处理、不触碰锁）
        """
        with self._lock:
            if self._success_processing:
                return "skip"
            self._success_processing = True
        try:
            # 获取token和cookies
            self._extract_login_info()
            from driver.cookies import expire
            # 先完成账号信息获取与令牌保存，确认成功后再清理二维码文件，
            # 避免前端在"登录处理中"阶段因文件消失而误判为"二维码已失效"
            if self._get_account_info() is not None:
                self.is_logged_in = True
                self._islogin = True
                self._auth_state = "success"
                print_success("登录成功！")
                self._clean_qr_code()
                return "ok"
            else:
                self._auth_state = "failed"
                print_error("处理登录失败: 未能获取账号信息(可能 token 为空)")
        except Exception as e:
            self._auth_state = "failed"
            print_error(f"处理登录失败: {str(e)}")
        return "failed"
    def _extract_login_info(self):
        """
        提取登录信息（token和cookies）
        """
        try:
            # 访问首页获取token
            # https://mp.weixin.qq.com/cgi-bin/loginpage?url=%2Fcgi-bin%2Fhome
            # https://mp.weixin.qq.com/cgi-bin/bizlogin?action=login
            
            # 优先访问扫码确认时微信下发的 redirect_url（即真实浏览器的登录落地页），
            # 该请求会写入登录会话 cookie 并在最终 URL/页面中携带 token；
            # 旧流程直接 POST bizlogin?action=login（密码登录接口）无法建立会话，
            # 导致后续获取账号信息报 invalid session(200003)
            redirect_url = None
            with self._lock:
                redirect_url = self._login_redirect_url
            if redirect_url:
                try:
                    if redirect_url.startswith('/'):
                        redirect_url = self.base_url + redirect_url
                    resp = self.session.get(redirect_url, timeout=15)
                    final_text = (getattr(resp, 'url', '') or '') + (resp.text or '')[:5000]
                    m = re.search(r'token=([^&\s"\'<>]+)', final_text)
                    if m and m.group(1) != 'null':
                        self.token = m.group(1)
                        with self._lock:
                            self.cookies = requests.utils.dict_from_cookiejar(self.session.cookies) if self.session.cookies else {}
                        return  # 会话已建立，无需再走旧登录接口
                    logger.warning("登录 redirect_url 未返回 token，回退到 bizlogin 流程")
                except Exception as e:
                    logger.warning(f"访问登录 redirect_url 失败: {str(e)}")

            # 执行登录POST请求（旧流程兜底）
            login_data = {
                "userlang": "zh_CN",
                "redirect_url": "",
                "cookie_forbidden": "0",
                "cookie_cleaned": "0", 
                "plugin_used": "0",
                "login_type": "3",
                "fingerprint": self.fingerprint,
                "token": "",
                "lang": "zh_CN",
                "f": "json",
                "ajax": "1"
            }
            
            # 发送登录请求
            response = self.session.post(
                "https://mp.weixin.qq.com/cgi-bin/bizlogin?action=login",
                data=login_data
            )
            

            response.raise_for_status()
            self.cookies = requests.utils.dict_from_cookiejar(self.session.cookies) if self.session.cookies else {}
            print(self.cookies)
            # 从URL或页面内容中提取token
            import re
            token_match = re.search(r'token=([^&\s"\']+)', response.text)
            if token_match:
                new_token = token_match.group(1)
                if new_token and new_token != 'null':
                    self.token = new_token
            # 兜底：bizlogin 未返回 token 时，保留 _check_login_status 从 redirect_url 提取的 token
            if not self.token:
                print_warning("bizlogin 未返回 token，尝试从首页/cookie 兜底获取")
                try:
                    home = self.session.get(self.home_url, params={'token': self.token or ''}, timeout=10)
                    m = re.search(r'token=([^&\s"\']+)', home.url + home.text)
                    if m and m.group(1) != 'null':
                        self.token = m.group(1)
                except Exception:
                    pass
            if not self.token:
                print_error("提取登录信息失败: 未获取到 token")
            
            
        except Exception as e:
            logger.error(f"提取登录信息失败: {str(e)}")

    def _cookie_string_to_dict(self,cookie_string: str) -> Dict[str, str]:
        """
        将cookie字符串转换为字典格式
        """
        cookie_dict = {}
        
        if not cookie_string or not isinstance(cookie_string, str):
            return cookie_dict
        
        # 按分号分割cookie字符串
        cookie_pairs = cookie_string.split(';')
        
        for pair in cookie_pairs:
            # 去除首尾空格
            pair = pair.strip()
            if not pair:
                continue
                
            # 按等号分割键值对
            if '=' in pair:
                key, value = pair.split('=', 1)  # 只分割第一个等号
                cookie_dict[key.strip()] = value.strip()
            else:
                # 如果没有等号，将整个字符串作为key，值为空字符串
                cookie_dict[pair] = ""
        
        return cookie_dict
    
    def _convert_cookies_to_list(self) -> list:
        """
        将 requests.Session 的 cookies 转换为列表格式
        兼容 Store.save() 期望的格式（类似 Playwright 的 get_cookies()）
        
        Returns:
            cookies 列表，每个元素包含 name, value, domain, path, expires 等字段
        """
        cookies_list = []
        for cookie in self.session.cookies:
            cookie_item = {
                'name': cookie.name,
                'value': cookie.value,
                'domain': cookie.domain if cookie.domain else '.weixin.qq.com',
                'path': cookie.path if cookie.path else '/',
            }
            if cookie.expires:
                cookie_item['expires'] = cookie.expires
            cookies_list.append(cookie_item)
        return cookies_list
    def _format_cookies_string(self) -> str:
        """
        格式化cookies为字符串
        
        Returns:
            cookies字符串
        """
        return '; '.join([f"{k}={v}" for k, v in self.cookies.items()])

    def _calculate_expiry(self) -> Optional[float]:
        """
        计算cookies过期时间
        
        Returns:
            过期时间戳
        """
        try:
            # 查找有过期时间的cookie
            for cookie in self.session.cookies:
                if cookie.expires:
                    return cookie.expires
            
            # 如果没有找到，返回默认过期时间（24小时后）
            return time.time() + 24 * 3600
            
        except Exception as e:
            logger.error(f"计算过期时间失败: {str(e)}")
            return None
    def get_cookie_expires(self,cookies):
        try:
            # 将cookie转换为字典
            cookies_dict =[]
            for cookie in cookies:
                if cookie.expires:
                    expiry_time = cookie.expires
                    cookies_dict.append({
                        'name': cookie.name,
                        'value': cookie.value,
                        'expires': expiry_time
                    })
        except requests.exceptions.RequestException as e:
            logger.error(f"获取cookie过期时间失败: {str(e)}")   
        return cookies_dict
        
    def _get_account_info(self) -> Optional[Dict[str, Any]]:
        """
        获取账号信息
        
        Returns:
            账号信息字典
        """
        try:
            # 这里需要根据实际页面结构获取账号信息
            response = self.session.get(self.home_url)
            response.raise_for_status()
            account_list=self._get_account_list()

            if account_list is None:
                print_error("获取账号列表失败")
                return None
            # 提取 biz_list 的第一项数据
            biz_list=account_list['biz_list']['list']
            first_biz_item = biz_list[0] if len(biz_list) > 0 else None

            print(first_biz_item)
            # 解析账号信息（需要根据实际页面结构调整）
            account_info = {
                'wx_app_name': first_biz_item.get('username',''),
                'wx_logo': first_biz_item.get('headimgurl',''),
                'wx_read_yesterday': 0,
                'wx_share_yesterday': 0,
                'wx_watch_yesterday': 0,
                'wx_yuan_count': 0,
                'wx_user_count': 0
            }
            from driver.cookies import expire
            # 将 requests cookies 转换为列表格式（兼容 Store.save）
            cookies_list = self._convert_cookies_to_list()
            # 将cookie转换为字典
            login_data = {
                            'cookies': self.cookies,
                            'cookies_str': self._format_cookies_string(),
                            'token': self.token,
                            'fingerprint': self.fingerprint,
                            'wx_login_url': self.qr_code_path,
                            'expiry': expire(self.cookies_dict if self.cookies_dict else cookies_list)
            }
            from driver.store import Store
            Store.save(cookies_list)
            set_token(login_data,account_info)
            if self.login_callback:
                self.login_callback(login_data, account_info)
            return account_info
            
        except Exception as e:
            print_error(f"获取账号信息失败: {str(e)}")
            return None

    async def switch_account(self,username:str=""):
        """切换微信公众号账号（异步）"""
        self.login_with_token()
        from driver.wx import WX_API
        return await WX_API.switch_account(username)
    def _redirect(self):
        url=f"https://mp.weixin.qq.com/cgi-bin/loginpage?url=/cgi-bin/home?t=home/index&lang=zh_CN&token={self.token}"
        response=self.session.get(url)
        response.raise_for_status()
        self.cookies = requests.utils.dict_from_cookiejar(response.cookies) if response.cookies else {}
        self.session.cookies.update(self.cookies)
        self.token=self.cookies.get("token")
        self._handle_login_success()

    def _get_account_list(self) -> Optional[Dict[str, Any]]:
        """
        获取账号列表
        
        Args:
            fingerprint: 指纹参数
            
        Returns:
            账号列表信息字典
        """
        try:
            if not self.token:
                logger.error("未获取到token，无法获取账号列表")
                return None
                
            # 构建请求URL
            url = f"{self.base_url}/cgi-bin/switchacct"
            # 保持会话固定的 fingerprint（勿用随机值覆盖，否则微信判定会话无效）
            # 设置请求参数
            params = {
                'action': 'get_acct_list',
                'fingerprint': self.fingerprint,
                'token': self.token,
                'lang': 'zh_CN',
                'f': 'json',
                'ajax': '1'
            }
            # 设置请求头
            headers = {
                'accept': '*/*',
                'accept-language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'sec-ch-ua': '"Not?A_Brand";v="99", "Chromium";v="130"',
                'sec-ch-ua-mobile': '?0',
                'sec-ch-ua-platform': '"Windows"',
                'sec-fetch-dest': 'empty',
                'sec-fetch-mode': 'cors',
                'sec-fetch-site': 'same-origin',
                'x-requested-with': 'XMLHttpRequest'
            }
            
            # 设置referrer
            referrer = f"{self.base_url}/cgi-bin/home?t=home/index&lang=zh_CN&token={self.token}"
            headers['Referer'] = referrer
            
            # 发送GET请求
            response = self.session.get(url, params=params, headers=headers)
            response.raise_for_status()
            self.cookies_dict=self.get_cookie_expires(response.cookies)
            # 解析JSON响应
            result = response.json()
            if 'base_resp' in result and result['base_resp']['ret'] == 0:
                # logger.info(f"获取账号列表成功: {result}")
                return result
            else:
                logger.warning(f"获取账号列表失败: {result['base_resp']}")
            return None
            
        except Exception as e:
            print_error(f"获取账号列表失败: {str(e)}")
            return None

    def _clean_qr_code(self):
        """
        清理二维码文件
        """
        try:
            if os.path.exists(self.qr_code_path):
                os.remove(self.qr_code_path)
        except Exception as e:
            logger.error(f"清理二维码文件失败: {str(e)}")

    def login_with_token(self, token: str="", cookies:Any = None) -> bool:
        """
        使用token登录
        
        Args:
            token: 登录token
            cookies: cookies字典
            
        Returns:
            是否登录成功
        """
        try:
            with self._lock:

                token=token or get_token("token")
                cookies=cookies or self._cookie_string_to_dict(get_token("cookie"))
                print(f"token: {token}")
                self.token = token
                
                if cookies:
                    self.session.cookies.update(cookies)
                    self.cookies = cookies
                
                # 验证token是否有效
                if not token or token == "":
                    print_warning("Token为空，请先登录")
                    return False
                
                # 验证登录状态
                response = self.session.get(f"{self.home_url}?token={token}")
                response.raise_for_status()
                
                # 严谨的登录成功判断
                # 1. 检查HTTP状态码
                if response.status_code != 200:
                    print_warning(f"登录验证失败，HTTP状态码: {response.status_code}")
                    return False
                
                # 2. 检查URL重定向
                if 'home' not in response.url:
                    print_warning(f"Token登录失败，重定向到: {response.url}")
                    return False
                
                # 3. 检查响应内容是否包含登录成功的关键标识
                # 微信公众平台首页通常包含特定的标识
                content = response.text
                login_indicators = [
                    'wx_app_name',  # 公众号名称
                    'user_name',    # 用户名
                    'nick_name',    # 昵称
                    'head_img',     # 头像
                    'account_list', # 账号列表
                    'data_ticket',  # 数据票据
                ]
                
                # 检查是否包含至少一个登录成功标识
                has_login_indicator = any(indicator in content for indicator in login_indicators)
                
                # 4. 检查是否包含登录失败标识
                fail_indicators = [
                    '请重新登录',
                    '登录超时',
                    'session过期',
                    'invalid session',
                    '请扫码登录',
                    'loginpage',  # 登录页面
                ]
                has_fail_indicator = any(indicator in content for indicator in fail_indicators)
                
                # 综合判断
                if has_fail_indicator:
                    from jobs.failauth import send_wx_code
                    import threading
                    threading.Thread(target=send_wx_code,args=(f"公众号平台登录失效,请重新登录",)).start()
                    print_warning("检测到登录失败标识，Token已失效")
                    return False
                
                if not has_login_indicator:
                    print_warning("未检测到登录成功标识，Token可能已失效")
                    return False
                
                # 所有检查通过，确认登录成功
                self.is_logged_in = True
                print_success("Token登录成功")
                return self._handle_login_success()
                    
        except Exception as e:
            print_error(f"Token登录失败: {str(e)}")
            raise e
            return False

    def logout(self):
        """
        登出
        """
        with self._lock:
            self.is_logged_in = False
            self.token = None
            self.cookies = {}
            self.session.cookies.clear()
            self._clean_qr_code()
            logger.info("已登出")

    def is_login_valid(self) -> bool:
        """
        检查登录是否有效
        
        Returns:
            登录是否有效
        """
        if not self.is_logged_in or not self.token:
            return False
        
        try:
            response = self.session.get(f"{self.home_url}?token={self.token}")
            return 'home' in response.url
        except:
            return False

    def get_session_info(self) -> Dict[str, Any]:
        """
        获取会话信息
        
        Returns:
            会话信息字典
        """
        return {
            'is_logged_in': self.is_logged_in,
            'token': self.token,
            'cookies': self.cookies,
            'cookies_str': self._format_cookies_string(),
            'expiry': self._calculate_expiry()
        }


    def Token(self,callback:Optional[Callable] = None):
        self.login_callback=callback
        rel= self.login_with_token()
        if rel==False:
            print_warning("未登录，Token登录失败")
        return rel
    def QRcode(self):
        return {
            "code":f"/{self.wx_login_url}?t={(time.time())}",
            "is_exists":self.GetHasCode(),
        }      
    def GetCode(self,CallBack=None,Notice=None):
        from core.print import print_warning
        if self.check_lock():
            print_warning("微信公众平台登录脚本正在运行，请勿重复运行")
            return {
                "code":f"/{self.wx_login_url}?t={(time.time())}",
                "is_exists":self.GetHasCode(),
            }
        from core.print import print_warning
        from core.thread import ThreadManager

        # 清理旧的二维码图片，避免前端展示过期图片
        if os.path.exists(self.qr_code_path):
            try:
                os.remove(self.qr_code_path)
            except Exception:
                pass

        self.thread = ThreadManager(target=self.get_qr_code,args=(CallBack,Notice))  # 传入函数名
        self.thread.start()  # 启动线程
        from core.ver import VERSION
        print(f"微信公众平台登录 v{VERSION}")

        # 等待二维码生成完成（最多 10 秒），避免前端收到 is_exists=false 后一直轮询
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.GetHasCode():
                break
            time.sleep(0.2)

        return {
            "code":f"/{self.wx_login_url}?t={(time.time())}",
            "is_exists":self.GetHasCode(),
        }
    def GetHasCode(self):
        """判断当前是否已经生成二维码图片文件（以绝对路径为准）。"""
        return os.path.exists(self.qr_code_path)

    def check_lock(self, timeout: int = 300) -> bool:
        """检查是否已有登录任务在运行（通过 data/lock.lock 锁文件）。

        旧实现误把二维码图片文件当作锁文件，导致：
        1. 已有二维码图片时无法重新生成新二维码；
        2. 二维码过期/失效后点击刷新无效。
        现在改为检查独立的 lock.lock 文件，并支持超时自动清理。
        """
        if not os.path.exists(self.lock_file_path):
            return False
        try:
            with open(self.lock_file_path, "r") as f:
                content = f.read().strip()
            if "|" in content:
                pid_str, ts_str = content.split("|", 1)
                pid = int(pid_str)
                ts = float(ts_str)
                # 锁超时，或者持有进程已不存在，则自动释放
                if time.time() - ts > timeout:
                    self._force_release_lock()
                    return False
                # 不依赖 psutil（可能未安装，导入失败会被静默吞掉导致死锁），
                # 改用标准库 os.kill(pid, 0) 判断进程是否存活
                try:
                    os.kill(pid, 0)
                except OSError:
                    # 进程不存在，自动释放锁
                    self._force_release_lock()
                    return False
                except Exception:
                    pass
            return True
        except Exception:
            # 锁文件损坏，强制释放
            self._force_release_lock()
            return False
    def set_lock(self):
        """创建锁定文件，写入当前进程PID和时间戳"""
        os.makedirs(os.path.dirname(self.lock_file_path), exist_ok=True)
        current_pid = os.getpid()
        with open(self.lock_file_path, 'w') as f:
            f.write(f"{current_pid}|{time.time()}")
        self.isLOCK = True
        
    def release_lock(self):
        """删除锁定文件"""
        try:
            # 只释放当前进程持有的锁
            if os.path.exists(self.lock_file_path):
                with open(self.lock_file_path, 'r') as f:
                    content = f.read().strip()
                parts = content.split('|')
                if parts and int(parts[0]) == os.getpid():
                    os.remove(self.lock_file_path)
            self.isLOCK = False
            return True
        except Exception:
            return False
    
    def _force_release_lock(self):
        """强制释放锁（用于清理过期或损坏的锁）"""
        try:
            if os.path.exists(self.lock_file_path):
                os.remove(self.lock_file_path)
        except Exception:
            pass
    def QrStatus(self):
        return {"login_status": self.HasLogin(), "qr_code": self.GetHasCode(), "status": self._auth_state}
    def HasLogin(self):
        return self._islogin and not self.GetHasCode()
    def Close(self):
        pass
# 创建全局实例
WeChat_api = WeChatAPI()


def get_qr_code(callback: Optional[Callable] = None, notice: Optional[Callable] = None) -> Dict[str, Any]:
    """
    获取登录二维码（全局函数）
    
    Args:
        callback: 登录成功回调函数
        notice: 通知回调函数
        
    Returns:
        二维码信息字典
    """
    return WeChat_api.get_qr_code(callback, notice)



def login_with_token(token:str="",cookies:Optional[Dict[str, str]]=None,login_callback: Optional[Callable] = None) -> bool:
    """
    使用token登录（全局函数）
    
    Args:
        token: 登录token
        cookies: cookies字典
        
    Returns:
        是否登录成功
    """
   
    
    WeChat_api.login_callback=login_callback
    return WeChat_api.login_with_token(token, cookies)


def get_session_info() -> Dict[str, Any]:
    """
    获取会话信息（全局函数）
    
    Returns:
        会话信息字典
    """
    return WeChat_api.get_session_info()


def logout():
    """
    登出（全局函数）
    """
    WeChat_api.logout()



if __name__ == "__main__":
    # 测试代码
    def login_success_callback(session_data, account_info):
        print("登录成功！")
        print(f"Token: {session_data.get('token')}")
        print(f"账号信息: {account_info}")
    
    def notice_callback(message):
        print(f"通知: {message}")
    
   
    
    # 保持程序运行以等待登录
    try:
         # 获取二维码
        result = WeChat_api.get_qr_code(login_success_callback, notice_callback)
        print(f"二维码结果: {result}")
        # while True:
        #     time.sleep(1)
    except KeyboardInterrupt:
        print("程序退出")
        logout()