# 🌍 Voyage Atlas - Multi-Agent Trip Planner

An intelligent AI-powered trip planning system that uses multiple specialized agents to create comprehensive, personalized travel itineraries with real-time data integration.

## ✨ Features

### 🤖 Multi-Agent Architecture
- **Orchestrator Agent**: Coordinates the entire planning workflow
- **Memory Agent**: Retrieves user preferences and trip history
- **Weather Agent**: Provides weather forecasts and seasonal guidance
- **Transport Agent**: Finds flights, trains, and cabs with real pricing
- **Hotel Agent**: Recommends accommodations based on preferences
- **Places Agent**: Discovers attractions, restaurants, and local experiences
- **Budget Agent**: Optimizes costs and provides financial breakdown
- **Itinerary Agent**: Creates day-by-day travel plans
- **Review Agent**: Validates and improves the final plan
- **PDF Generator**: Produces downloadable travel reports

### 🚀 Key Capabilities
- **Real-time Data Integration**: Uses Tavily API for live travel information
- **AI-Powered Recommendations**: OpenAI integration for intelligent suggestions
- **Comprehensive Planning**: Covers transport, accommodation, attractions, dining, and budget
- **Interactive UI**: Modern React frontend with progress tracking
- **PDF Reports**: Professional travel documentation with detailed itineraries
- **Memory System**: Learns from user preferences for personalized experiences

### 🎯 Smart Features
- Dynamic attraction and restaurant recommendations
- Real-time flight/train/cab pricing and schedules
- Weather-aware itinerary planning
- Budget optimization and cost breakdown
- Multi-format itinerary support (traditional & narrative)
- Semantic search for user preferences

## 🛠 Tech Stack

### Backend
- **FastAPI**: High-performance web framework
- **LangGraph**: Multi-agent workflow orchestration
- **OpenAI**: AI reasoning and content generation
- **Tavily**: Real-time web search and data extraction
- **MongoDB**: Trip history and user data storage
- **ReportLab**: PDF generation
- **Pydantic**: Data validation and settings

### Frontend
- **React**: Modern UI framework
- **Vite**: Fast development build tool
- **Lucide React**: Beautiful icon library
- **Custom CSS**: Travel-themed responsive design

### External APIs
- **Tavily Search**: Real-time travel data
- **OpenWeatherMap**: Weather forecasts
- **Nominatim**: Location services
- **OpenAI**: AI-powered recommendations

## 🚀 Quick Start

### Prerequisites
- Python 3.11+
- Node.js 18+
- MongoDB (optional, has in-memory fallback)

### Environment Setup
```bash
# Clone the repository
git clone <repository-url>
cd Trip-planner

# Copy environment template
cp .env.example .env
```

### Configure API Keys
Edit `.env` with your API keys:
```env
# OpenAI (required for AI features)
OPENAI_API_KEY=your_openai_api_key

# Tavily Search (required for real-time data)
TAVILY_API_KEY=your_tavily_api_key

# Optional APIs
OPENWEATHERMAP_API_KEY=your_weather_api_key
SERPER_API_KEY=your_serper_api_key
EXCHANGERATE_API_KEY=your_exchange_rate_api_key

# LangSmith Tracing (optional)
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_langsmith_api_key
LANGSMITH_PROJECT=multi-agent-trip-planner
```

### Backend Setup
```bash
cd backend

# Create virtual environment
python -m venv .venv

# Activate (Windows)
.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# Start the server
uvicorn app.main:app --reload --port 8000
```

### Frontend Setup
```bash
cd frontend

# Install dependencies
npm install

# Start development server
npm run dev
```

Open your browser to `http://localhost:5173`

## 📖 Usage Guide

### Planning Your Trip
1. **Enter Trip Details**: Source, destination, dates, budget, travelers
2. **Set Preferences**: Hotel type, food preferences, transport options
3. **Add Interests**: Places you want to visit, activities you enjoy
4. **Generate Plan**: Click "Plan Trip" and watch the AI agents work
5. **Review Results**: Explore different sections (overview, transport, hotels, etc.)
6. **Download PDF**: Get a comprehensive travel report

### Understanding the Progress Bar
- Shows real-time planning progress
- Displays percentage completion
- Updates as each agent completes its work
- No technical details - just smooth progress indication

### Key Sections
- **Overview**: Trip summary and route information
- **Transport**: Flights, trains, and cabs with real pricing
- **Hotels**: Accommodation recommendations with ratings
- **Weather**: Forecasts and seasonal guidance
- **Places**: Attractions, restaurants, and local experiences
- **Itinerary**: Day-by-day travel plans
- **Budget**: Cost breakdown and optimization
- **Food**: Culinary recommendations and local cuisine
- **Safety**: Travel tips and emergency contacts

## 🧪 Testing

```bash
cd backend
pytest
```

## 🔧 Configuration

### API Configuration
All APIs have safe fallbacks when keys are missing:
- **Tavily**: Falls back to estimated transport options
- **OpenAI**: Uses deterministic responses without AI
- **Weather**: Uses generic seasonal advice
- **Location**: Uses coordinate-based services

### Customization
- Modify `backend/app/core/config.py` for settings
- Update `frontend/src/styles.css` for styling
- Extend agents in `backend/app/agents/nodes.py`

## 📊 Architecture

```
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   React UI      │◄──►│   FastAPI       │◄──►│   LangGraph      │
│                 │    │                  │    │   Workflow       │
│ - Form Input   │    │ - API Routes     │    │                 │
│ - Progress Bar  │    │ - PDF Generation │    │ - Agent Coord   │
│ - Results View │    │ - Data Validation│    │ - Memory Store   │
└─────────────────┘    └──────────────────┘    └─────────────────┘
                                │
                                ▼
                       ┌─────────────────┐
                       │   External APIs │
                       │                 │
                       │ - Tavily Search │
                       │ - OpenAI        │
                       │ - Weather APIs  │
                       │ - Location APIs │
                       └─────────────────┘
```

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## 📝 License

This project is for portfolio and educational purposes.

## 🆘 Troubleshooting

### Common Issues
- **API Key Errors**: Ensure all required keys are in `.env`
- **PDF Preview Issues**: Check browser console for CORS errors
- **Slow Performance**: Monitor API rate limits and quotas
- **Memory Issues**: Restart services if memory usage is high

### Debug Mode
Enable detailed logging:
```env
LANGSMITH_TRACING=true
DEBUG=true
```

## 🌟 What Makes This Special

- **Production-Ready**: Real APIs, error handling, and professional UI
- **AI-Driven**: Intelligent recommendations and planning
- **Multi-Agent**: Specialized agents for different aspects of travel
- **Real-Time Data**: Live pricing, weather, and availability
- **User-Centric**: Memory system for personalized experiences
- **Professional Output**: High-quality PDF reports and documentation

Perfect for demonstrating advanced AI agent capabilities, API integration, and modern web development skills.
