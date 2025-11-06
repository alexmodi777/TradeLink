# TradeLink Backend V2 - Professional Trading Platform
# File: main.py

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, List
import sqlite3
import yfinance as yf
from datetime import datetime, timedelta
import uvicorn
import json
import asyncio

app = FastAPI(title="TradeLink API V2")

# Enhanced CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Database setup
def init_db():
    conn = sqlite3.connect('tradelink_v2.db')
    c = conn.cursor()
    
    # Users table
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (id INTEGER PRIMARY KEY, 
                  username TEXT UNIQUE, 
                  email TEXT UNIQUE,
                  balance REAL DEFAULT 100000.0,
                  xp INTEGER DEFAULT 0,
                  level INTEGER DEFAULT 1,
                  created_at TEXT)''')
    
    # Trades table with more details
    c.execute('''CREATE TABLE IF NOT EXISTS trades
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  symbol TEXT,
                  action TEXT,
                  quantity REAL,
                  price REAL,
                  total REAL,
                  fee REAL DEFAULT 0,
                  pnl REAL DEFAULT 0,
                  timestamp TEXT,
                  status TEXT DEFAULT 'completed',
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # Portfolio table
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio
                 (user_id INTEGER,
                  symbol TEXT,
                  quantity REAL,
                  avg_price REAL,
                  total_invested REAL,
                  PRIMARY KEY(user_id, symbol),
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # Watchlist table
    c.execute('''CREATE TABLE IF NOT EXISTS watchlist
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  symbol TEXT,
                  added_at TEXT,
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # Achievements table
    c.execute('''CREATE TABLE IF NOT EXISTS achievements
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  achievement_type TEXT,
                  title TEXT,
                  earned_at TEXT,
                  xp_awarded INTEGER,
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # AI Chat history
    c.execute('''CREATE TABLE IF NOT EXISTS ai_chats
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER,
                  message TEXT,
                  response TEXT,
                  timestamp TEXT,
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # Create demo user
    c.execute("""INSERT OR IGNORE INTO users 
                 (id, username, email, balance, xp, level, created_at) 
                 VALUES (1, 'demo_trader', 'demo@tradelink.app', 100000.0, 0, 1, ?)""",
              (datetime.now().isoformat(),))
    
    conn.commit()
    conn.close()

init_db()

# Pydantic models
class TradeRequest(BaseModel):
    user_id: int = 1
    symbol: str
    action: str  # BUY or SELL
    quantity: float
    order_type: str = "market"  # market, limit, stop

class OrderBookEntry(BaseModel):
    price: float
    size: float
    total: float

class AITutorRequest(BaseModel):
    user_id: int = 1
    message: str
    context: Optional[dict] = None

# Helper functions
def get_db():
    conn = sqlite3.connect('tradelink_v2.db')
    conn.row_factory = sqlite3.Row
    return conn

def get_stock_price(symbol: str) -> Optional[dict]:
    """Get real-time stock price with additional data"""
    try:
        stock = yf.Ticker(symbol)
        info = stock.info
        history = stock.history(period="5d")
        
        if len(history) < 1:
            return None
            
        current_price = history['Close'].iloc[-1]
        prev_price = history['Close'].iloc[-2] if len(history) > 1 else current_price
        change = current_price - prev_price
        change_percent = (change / prev_price) * 100
        
        # Get more data points for mini chart
        price_data = history['Close'].tolist()[-20:]  # Last 20 data points
        
        return {
            "symbol": symbol.upper(),
            "price": round(current_price, 2),
            "change": round(change, 2),
            "change_percent": round(change_percent, 2),
            "company_name": info.get('longName', symbol),
            "volume": history['Volume'].iloc[-1] if len(history) > 0 else 0,
            "high_24h": round(history['High'].max(), 2) if len(history) > 0 else current_price,
            "low_24h": round(history['Low'].min(), 2) if len(history) > 0 else current_price,
            "market_cap": info.get('marketCap', 0),
            "price_data": [round(p, 2) for p in price_data]
        }
    except Exception as e:
        print(f"Error fetching price for {symbol}: {e}")
        return None

def calculate_fee(total: float) -> float:
    """Calculate trading fee (0.1%)"""
    return round(total * 0.001, 2)

def check_achievements(user_id: int, conn):
    """Check and award achievements"""
    c = conn.cursor()
    
    # Get user stats
    trades = c.execute("SELECT COUNT(*) FROM trades WHERE user_id = ?", (user_id,)).fetchone()[0]
    portfolio = c.execute("SELECT COUNT(*) FROM portfolio WHERE user_id = ?", (user_id,)).fetchone()[0]
    
    achievements = []
    
    # First trade achievement
    if trades == 1:
        achievements.append(("first_trade", "First Steps", 50))
    
    # Portfolio diversity
    if portfolio >= 5:
        achievements.append(("diversified", "Diversified Trader", 100))
    
    # Trade milestones
    if trades == 10:
        achievements.append(("10_trades", "Active Trader", 75))
    elif trades == 50:
        achievements.append(("50_trades", "Experienced Trader", 150))
    elif trades == 100:
        achievements.append(("100_trades", "Trading Master", 300))
    
    # Award achievements
    for ach_type, title, xp in achievements:
        # Check if already earned
        existing = c.execute(
            "SELECT id FROM achievements WHERE user_id = ? AND achievement_type = ?",
            (user_id, ach_type)
        ).fetchone()
        
        if not existing:
            c.execute(
                "INSERT INTO achievements (user_id, achievement_type, title, earned_at, xp_awarded) VALUES (?, ?, ?, ?, ?)",
                (user_id, ach_type, title, datetime.now().isoformat(), xp)
            )
            c.execute("UPDATE users SET xp = xp + ? WHERE id = ?", (xp, user_id))
            conn.commit()

# API Endpoints

@app.get("/")
def read_root():
    return {"message": "TradeLink API V2", "status": "running", "version": "2.0.0"}

@app.get("/api/quote/{symbol}")
def get_quote(symbol: str):
    """Get detailed stock quote"""
    quote = get_stock_price(symbol)
    if not quote:
        raise HTTPException(status_code=404, detail="Stock symbol not found")
    return quote

@app.get("/api/market/trending")
def get_trending():
    """Get trending stocks"""
    symbols = ["AAPL", "TSLA", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "BTC-USD", "ETH-USD"]
    trending = []
    
    for symbol in symbols:
        data = get_stock_price(symbol)
        if data:
            trending.append(data)
    
    return {"trending": trending}

@app.get("/api/user/{user_id}")
def get_user(user_id: int):
    """Get user profile"""
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return {
        "id": user['id'],
        "username": user['username'],
        "email": user['email'],
        "balance": round(user['balance'], 2),
        "xp": user['xp'],
        "level": user['level'],
        "created_at": user['created_at']
    }

@app.get("/api/portfolio/{user_id}")
def get_portfolio(user_id: int):
    """Get user's portfolio with real-time values"""
    conn = get_db()
    holdings = conn.execute(
        "SELECT symbol, quantity, avg_price, total_invested FROM portfolio WHERE user_id = ?", 
        (user_id,)
    ).fetchall()
    conn.close()
    
    portfolio = []
    total_value = 0
    total_invested = 0
    
    for holding in holdings:
        current_data = get_stock_price(holding['symbol'])
        if current_data:
            current_price = current_data['price']
            position_value = holding['quantity'] * current_price
            invested = holding['total_invested']
            profit_loss = position_value - invested
            
            portfolio.append({
                "symbol": holding['symbol'],
                "quantity": holding['quantity'],
                "avg_price": round(holding['avg_price'], 2),
                "current_price": current_price,
                "value": round(position_value, 2),
                "invested": round(invested, 2),
                "profit_loss": round(profit_loss, 2),
                "profit_loss_percent": round((profit_loss / invested) * 100, 2) if invested > 0 else 0,
                "change_24h": current_data['change_percent']
            })
            total_value += position_value
            total_invested += invested
    
    return {
        "holdings": portfolio,
        "total_value": round(total_value, 2),
        "total_invested": round(total_invested, 2),
        "total_pnl": round(total_value - total_invested, 2),
        "total_pnl_percent": round(((total_value - total_invested) / total_invested) * 100, 2) if total_invested > 0 else 0
    }

@app.post("/api/trade")
def execute_trade(trade: TradeRequest):
    """Execute a trade with fees"""
    conn = get_db()
    
    # Get current stock price
    stock_data = get_stock_price(trade.symbol)
    if not stock_data:
        raise HTTPException(status_code=404, detail="Invalid stock symbol")
    
    price = stock_data['price']
    total_cost = price * trade.quantity
    fee = calculate_fee(total_cost)
    
    # Get user balance
    user = conn.execute("SELECT balance FROM users WHERE id = ?", (trade.user_id,)).fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    current_balance = user['balance']
    
    if trade.action.upper() == "BUY":
        total_with_fee = total_cost + fee
        if current_balance < total_with_fee:
            raise HTTPException(status_code=400, detail="Insufficient funds")
        
        new_balance = current_balance - total_with_fee
        conn.execute("UPDATE users SET balance = ?, xp = xp + 10 WHERE id = ?", 
                    (new_balance, trade.user_id))
        
        # Update portfolio
        existing = conn.execute(
            "SELECT quantity, avg_price, total_invested FROM portfolio WHERE user_id = ? AND symbol = ?",
            (trade.user_id, trade.symbol.upper())
        ).fetchone()
        
        if existing:
            new_quantity = existing['quantity'] + trade.quantity
            new_total_invested = existing['total_invested'] + total_cost
            new_avg = new_total_invested / new_quantity
            conn.execute(
                "UPDATE portfolio SET quantity = ?, avg_price = ?, total_invested = ? WHERE user_id = ? AND symbol = ?",
                (new_quantity, new_avg, new_total_invested, trade.user_id, trade.symbol.upper())
            )
        else:
            conn.execute(
                "INSERT INTO portfolio (user_id, symbol, quantity, avg_price, total_invested) VALUES (?, ?, ?, ?, ?)",
                (trade.user_id, trade.symbol.upper(), trade.quantity, price, total_cost)
            )
        
    elif trade.action.upper() == "SELL":
        holding = conn.execute(
            "SELECT quantity, avg_price, total_invested FROM portfolio WHERE user_id = ? AND symbol = ?",
            (trade.user_id, trade.symbol.upper())
        ).fetchone()
        
        if not holding or holding['quantity'] < trade.quantity:
            raise HTTPException(status_code=400, detail="Insufficient shares to sell")
        
        total_after_fee = total_cost - fee
        pnl = (price - holding['avg_price']) * trade.quantity
        
        new_balance = current_balance + total_after_fee
        conn.execute("UPDATE users SET balance = ?, xp = xp + 10 WHERE id = ?", 
                    (new_balance, trade.user_id))
        
        # Update portfolio
        new_quantity = holding['quantity'] - trade.quantity
        if new_quantity == 0:
            conn.execute(
                "DELETE FROM portfolio WHERE user_id = ? AND symbol = ?",
                (trade.user_id, trade.symbol.upper())
            )
        else:
            new_total_invested = holding['total_invested'] * (new_quantity / holding['quantity'])
            conn.execute(
                "UPDATE portfolio SET quantity = ?, total_invested = ? WHERE user_id = ? AND symbol = ?",
                (new_quantity, new_total_invested, trade.user_id, trade.symbol.upper())
            )
    else:
        raise HTTPException(status_code=400, detail="Action must be BUY or SELL")
    
    # Record trade
    conn.execute(
        "INSERT INTO trades (user_id, symbol, action, quantity, price, total, fee, pnl, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (trade.user_id, trade.symbol.upper(), trade.action.upper(), trade.quantity, price, total_cost, fee, pnl if trade.action.upper() == "SELL" else 0, datetime.now().isoformat())
    )
    
    conn.commit()
    
    # Check for achievements
    check_achievements(trade.user_id, conn)
    
    conn.close()
    
    return {
        "success": True,
        "action": trade.action.upper(),
        "symbol": trade.symbol.upper(),
        "quantity": trade.quantity,
        "price": price,
        "total": round(total_cost, 2),
        "fee": round(fee, 2),
        "pnl": round(pnl if trade.action.upper() == "SELL" else 0, 2),
        "xp_earned": 10,
        "message": f"Successfully {trade.action.lower()} {trade.quantity} shares of {trade.symbol.upper()}"
    }

@app.get("/api/trades/{user_id}")
def get_trade_history(user_id: int, limit: int = 50):
    """Get user's trade history"""
    conn = get_db()
    trades = conn.execute(
        "SELECT * FROM trades WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
        (user_id, limit)
    ).fetchall()
    conn.close()
    
    return {
        "trades": [dict(trade) for trade in trades]
    }

@app.get("/api/achievements/{user_id}")
def get_achievements(user_id: int):
    """Get user achievements"""
    conn = get_db()
    achievements = conn.execute(
        "SELECT * FROM achievements WHERE user_id = ? ORDER BY earned_at DESC",
        (user_id,)
    ).fetchall()
    conn.close()
    
    return {
        "achievements": [dict(ach) for ach in achievements]
    }

@app.post("/api/ai/tutor")
async def ai_tutor(request: AITutorRequest):
    """AI Trading Tutor (placeholder - integrate with OpenAI later)"""
    # For now, return canned responses
    responses = {
        "what is trading": "Trading is buying and selling financial instruments like stocks to make a profit. Start with understanding market basics, risk management, and practice with paper trading like here on TradeLink!",
        "how to start": "Great question! Start by: 1) Learning basics (stocks, markets, orders), 2) Practice paper trading (no real money), 3) Develop a strategy, 4) Manage risk carefully. You're already on the right track using TradeLink!",
        "risk management": "Risk management is crucial! Never invest more than you can afford to lose. Diversify your portfolio, use stop-loss orders, and don't let emotions drive decisions. The 1% rule: never risk more than 1% of your portfolio on a single trade.",
    }
    
    message_lower = request.message.lower()
    response = "I'm here to help you learn trading! Ask me about: trading basics, risk management, technical analysis, or strategies. What would you like to know?"
    
    for key, value in responses.items():
        if key in message_lower:
            response = value
            break
    
    # Save chat history
    conn = get_db()
    conn.execute(
        "INSERT INTO ai_chats (user_id, message, response, timestamp) VALUES (?, ?, ?, ?)",
        (request.user_id, request.message, response, datetime.now().isoformat())
    )
    conn.commit()
    conn.close()
    
    return {
        "response": response,
        "timestamp": datetime.now().isoformat()
    }

@app.get("/api/orderbook/{symbol}")
def get_orderbook(symbol: str):
    """Get simulated order book data"""
    stock_data = get_stock_price(symbol)
    if not stock_data:
        raise HTTPException(status_code=404, detail="Symbol not found")
    
    price = stock_data['price']
    
    # Generate simulated order book
    bids = []
    asks = []
    
    for i in range(10):
        bid_price = round(price - (i * 0.1), 2)
        ask_price = round(price + (i * 0.1), 2)
        
        bids.append({
            "price": bid_price,
            "size": round(100 + (i * 50), 2),
            "total": round(bid_price * (100 + i * 50), 2)
        })
        
        asks.append({
            "price": ask_price,
            "size": round(100 + (i * 50), 2),
            "total": round(ask_price * (100 + i * 50), 2)
        })
    
    return {
        "symbol": symbol.upper(),
        "bids": bids,
        "asks": asks
    }

if __name__ == "__main__":
    print("🚀 TradeLink Backend V2 Starting...")
    print("📊 Enhanced features: Order book, AI tutor, achievements")
    print("🌐 API running at http://localhost:8000")
    print("📖 Docs at http://localhost:8000/docs")
    uvicorn.run(app, host="0.0.0.0", port=8000)
