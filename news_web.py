import streamlit as st
import feedparser
from openai import OpenAI
import sqlite3
import time
import socket

# ================= 1. 初始化配置 =================
# 安全读取密钥（不再硬编码在代码里）
api_key = st.secrets["DEEPSEEK_API_KEY"]
client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

# 初始化数据库
conn = sqlite3.connect('tech_news.db', check_same_thread=False)
c = conn.cursor()

# 新闻表
c.execute('''CREATE TABLE IF NOT EXISTS news_v3 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, title TEXT, summary TEXT, link TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

# 源表（动态添加源）
c.execute('''CREATE TABLE IF NOT EXISTS sources 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, url TEXT UNIQUE)''')

# 如果源表是空的，塞入默认源
c.execute("SELECT COUNT(*) FROM sources")
if c.fetchone()[0] == 0:
    default_sources = [
        ("Hacker News", "https://news.ycombinator.com/rss"),
        ("MIT科技评论", "https://www.technologyreview.com/feed/"),
        ("Wired", "https://www.wired.com/feed/rss"),
        ("Solidot (奇客资讯)", "https://www.solidot.org/index.rss")
    ]
    c.executemany("INSERT INTO sources (name, url) VALUES (?, ?)", default_sources)
conn.commit()

# ================= 2. 核心逻辑 =================
def fetch_and_summarize():
    socket.setdefaulttimeout(5)  # 网络请求最多 5 秒
    total_new = 0
    max_fetch = 5  # ⚠️ 熔断机制：每次点击最多只抓 5 条，防止卡太久
    
    c.execute("SELECT name, url FROM sources")
    all_sources = c.fetchall()
    
    for source_name, feed_url in all_sources:
        # 如果已经抓够了 5 条，立刻停止遍历后面的源
        if total_new >= max_fetch:
            break
            
        try:
            feed = feedparser.parse(feed_url)
            entries = feed.entries[:2] 
            
            for entry in entries:
                if total_new >= max_fetch: # 再次检查是否达到上限
                    break
                    
                title = entry.title
                link = entry.link
                
                # 去重
                c.execute("SELECT * FROM news_v3 WHERE title = ?", (title,))
                if c.fetchone():
                    continue 
                
                # AI 总结
                prompt = f"你是一个资深编辑。请根据下面的新闻标题，用中文写一段60字左右的极简快讯。如果是外文，请先翻译再总结；如果是中文，直接总结。要通俗易懂，抓人眼球，不要废话。\n新闻标题：{title}"
                try:
                    ai_response = client.chat.completions.create(
                        model="deepseek-flash",
                        messages=[{"role": "user", "content": prompt}],
                        timeout=15 # AI 思考最多 15 秒
                    )
                    summary = ai_response.choices[0].message.content
                except Exception as e:
                    summary = f"AI 总结失败：{e}"
                
                c.execute("INSERT INTO news_v3 (source, title, summary, link) VALUES (?, ?, ?, ?)", 
                          (source_name, title, summary, link))
                conn.commit()
                total_new += 1
                time.sleep(0.5) 
                
        except Exception as e:
            print(f"抓取 {source_name} 失败：{e}")
            
    return total_new

def ai_search_news(query):
    c.execute("SELECT source, title, summary, link FROM news_v3")
    all_news = c.fetchall()
    if not all_news:
        return []
    
    news_titles = "\n".join([f"ID:{i} - 标题:{news[1]}" for i, news in enumerate(all_news[:100])])
    
    prompt = f"""你是一个新闻搜索助手。用户输入了搜索词："{query}"。
请从下面的新闻列表中，找出与用户搜索词最相关的新闻。
请直接返回对应的 ID 数字，用英文逗号隔开（比如：0, 3, 5）。
如果没有相关的，请直接返回：无。
新闻列表：
{news_titles}"""
    
    try:
        response = client.chat.completions.create(
            model="deepseek-flash",
            messages=[{"role": "user", "content": prompt}],
            timeout=10
        )
        result = response.choices[0].message.content
        if "无" in result:
            return []
        ids = [int(x.strip()) for x in result.split(",") if x.strip().isdigit()]
        return [all_news[i] for i in ids if i < len(all_news)]
    except Exception as e:
        print(f"搜索失败: {e}")
        return []

# ================= 3. 网页前端 =================
st.set_page_config(page_title="视界·View", page_icon="🌍", layout="wide")

col_title, col_login = st.columns([7, 3])

with col_title:
    st.title("🌍 视界·View")
    st.markdown("为你捕捉世界上最酷、最前沿、最新鲜的奇闻轶事，AI 极简总结。")

with col_login:
    st.write("") 
    st.write("")
    admin_password = st.text_input("🔒 管理员登录", type="password", label_visibility="collapsed", placeholder="管理员密码")
    
    search_query = st.text_input("🔍 AI 智能搜索", placeholder="搜索你想看的新闻...")
    
   # 从保险柜读取管理员密码，如果读不到，就用本地的 view2026 兜底
try:
    real_admin_pwd = st.secrets["ADMIN_PASSWORD"]
except KeyError:
    real_admin_pwd = "view2026"

    if admin_password == real_admin_pwd:
        st.success("✅ 管理员模式")
        if st.button("🔄 抓取更新", use_container_width=True, type="primary"):
            with st.spinner("正在抓取并让 AI 总结..."):
                new_count = fetch_and_summarize()
                st.session_state['fetch_msg'] = f"🎉 成功抓取 {new_count} 条新内容！" if new_count > 0 else "🕊️ 暂无新内容。"
                st.rerun()
                
        with st.expander("➕ 添加新闻源"):
            new_source_name = st.text_input("网站名称 (如: 36氪)")
            new_source_url = st.text_input("RSS 链接 (https://...)")
            if st.button("确认添加"):
                if new_source_name and new_source_url:
                    try:
                        c.execute("INSERT INTO sources (name, url) VALUES (?, ?)", (new_source_name, new_source_url))
                        conn.commit()
                        st.success(f"✅ 添加成功！下次抓取将包含 {new_source_name}")
                        time.sleep(1)
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.warning("⚠️ 这个 RSS 链接已经存在了哦！")
                else:
                    st.warning("请把网站名称和 RSS 链接都填完整。")
                    
    else:
        if admin_password != "":
            st.error("❌ 密码错误")
            
        if st.button("🔄 抓取更新", use_container_width=True):
            with st.spinner("正在为您抓取最新资讯..."):
                new_count = fetch_and_summarize()
                st.session_state['fetch_msg'] = f"🎉 成功抓取 {new_count} 条新内容！" if new_count > 0 else "🕊️ 暂无新内容。"
                st.rerun()
            
        if st.button("🔄 抓取更新", use_container_width=True):
            with st.spinner("正在为您抓取最新资讯..."):
                new_count = fetch_and_summarize()
                st.session_state['fetch_msg'] = f"🎉 成功抓取 {new_count} 条新内容！" if new_count > 0 else "🕊️ 暂无新内容。"
                st.rerun()

st.divider()

if 'fetch_msg' in st.session_state:
    st.info(st.session_state['fetch_msg'])

# ================= 4. 新闻展示区 =================
if search_query:
    with st.spinner("AI 正在分析你的搜索意图..."):
        search_results = ai_search_news(search_query)
        
    if search_results:
        st.markdown(f"**🔍 搜索 `{search_query}` 的结果：**")
        for source, title, summary, link in search_results:
            with st.container():
                st.caption(f"📡 来源：{source}")
                st.subheader(title)
                st.write(summary)
                st.markdown(f"[阅读原文 ↗]({link})")
                st.divider()
    else:
        st.warning("没有找到相关的新闻，试试其他关键词吧。")
else:
    c.execute("SELECT source, title, summary, link FROM news_v3 ORDER BY id DESC")
    news_list = c.fetchall()
    
    if not news_list:
        st.info("还没有内容，请点击右上角按钮抓取。")
    else:
        for source, title, summary, link in news_list:
            with st.container():
                st.caption(f"📡 来源：{source}")
                st.subheader(title)
                st.write(summary)
                st.markdown(f"[阅读原文 ↗]({link})")
                st.divider()
