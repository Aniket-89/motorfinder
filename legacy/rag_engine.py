"""
RAG Engine for UAV Motor Data
Handles data ingestion, vector storage, and query processing
Uses numpy + sentence-transformers for simple, reliable vector search
"""
import pandas as pd
import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity
from typing import List, Dict, Any, Optional
import os
import pickle
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from .config import Config


class ConversationMemory:
    """Session-based conversation memory"""
    
    def __init__(self, max_messages: int = 10, session_timeout_minutes: int = 30):
        self.sessions: Dict[str, Dict] = defaultdict(lambda: {
            "messages": [],
            "last_active": datetime.now()
        })
        self.max_messages = max_messages
        self.session_timeout = timedelta(minutes=session_timeout_minutes)
    
    def create_session(self) -> str:
        """Create a new session and return its ID"""
        session_id = str(uuid.uuid4())
        self.sessions[session_id] = {
            "messages": [],
            "last_active": datetime.now()
        }
        return session_id
    
    def add_message(self, session_id: str, role: str, content: str):
        """Add a message to the session history"""
        if session_id not in self.sessions:
            self.sessions[session_id] = {"messages": [], "last_active": datetime.now()}
        
        self.sessions[session_id]["messages"].append({
            "role": role,
            "content": content
        })
        self.sessions[session_id]["last_active"] = datetime.now()
        
        # Keep only last N messages
        if len(self.sessions[session_id]["messages"]) > self.max_messages:
            self.sessions[session_id]["messages"] = self.sessions[session_id]["messages"][-self.max_messages:]
    
    def get_history(self, session_id: str) -> List[Dict[str, str]]:
        """Get conversation history for a session"""
        if session_id not in self.sessions:
            return []
        return self.sessions[session_id]["messages"]
    
    def get_context_string(self, session_id: str) -> str:
        """Get formatted conversation history for LLM context"""
        history = self.get_history(session_id)
        if not history:
            return ""
        
        formatted = []
        for msg in history[-6:]:  # Last 3 exchanges (6 messages)
            role = "User" if msg["role"] == "user" else "Assistant"
            formatted.append(f"{role}: {msg['content']}")
        
        return "\n".join(formatted)
    
    def clear_session(self, session_id: str):
        """Clear a session's history"""
        if session_id in self.sessions:
            self.sessions[session_id]["messages"] = []
    
    def cleanup_expired(self):
        """Remove expired sessions"""
        now = datetime.now()
        expired = [
            sid for sid, data in self.sessions.items()
            if now - data["last_active"] > self.session_timeout
        ]
        for sid in expired:
            del self.sessions[sid]


class DataIngestion:
    """Handles loading and processing motor data"""
    
    def __init__(self):
        self.df: Optional[pd.DataFrame] = None
    
    def load_csv(self, filepath: str = None) -> pd.DataFrame:
        """Load motor data from CSV"""
        filepath = filepath or Config.MOTORS_CSV
        self.df = pd.read_csv(filepath)
        return self.df
    
    def get_documents(self) -> List[Dict[str, Any]]:
        """Convert motor data to documents for embedding"""
        if self.df is None:
            self.load_csv()
        
        documents = []
        for idx, row in self.df.iterrows():
            # Create a rich text description for each motor entry
            # New format: Type, Voltage (V), Propeller, Throttle, Thrust (g), Torque (N*m), Current (A), RPM, Power (W), Efficiency (g/W), Operating Temperature (℃)
            doc_text = f"""
Motor Type: {row['Type']}
Voltage: {row['Voltage (V)']}V
Propeller: {row['Propeller']}
Throttle: {row['Throttle']}
Thrust: {row['Thrust (g)']}g
Torque: {row['Torque (N*m)']} N*m
Current: {row['Current (A)']}A
RPM: {row['RPM']}
Power: {row['Power (W)']}W
Efficiency: {row['Efficiency (g/W)']} g/W
Operating Temperature: {row['Operating Temperature (℃)']}°C
""".strip()
            
            # Parse throttle percentage
            throttle_str = str(row['Throttle']).replace('%', '')
            try:
                throttle_val = int(throttle_str)
            except:
                throttle_val = 0
            
            documents.append({
                "id": f"motor_{idx}",
                "text": doc_text,
                "metadata": {
                    "motor_type": str(row['Type']),
                    "voltage": float(row['Voltage (V)']),
                    "propeller": str(row['Propeller']),
                    "throttle": throttle_val,
                    "thrust": int(row['Thrust (g)']),
                    "torque": float(row['Torque (N*m)']),
                    "current": float(row['Current (A)']),
                    "rpm": int(row['RPM']),
                    "power": int(row['Power (W)']),
                    "efficiency": float(row['Efficiency (g/W)']),
                    "temperature": int(row['Operating Temperature (℃)'])
                }
            })
        
        return documents


class VectorStore:
    """Simple vector store using numpy and sentence-transformers"""
    
    def __init__(self):
        print(f"Loading embedding model: {Config.EMBEDDING_MODEL}...")
        self.model = SentenceTransformer(Config.EMBEDDING_MODEL)
        self.documents: List[Dict[str, Any]] = []
        self.embeddings: Optional[np.ndarray] = None
        print("Embedding model loaded!")
    
    def add_documents(self, documents: List[Dict[str, Any]]):
        """Add documents to vector store"""
        if not documents:
            return
        
        self.documents = documents
        texts = [d["text"] for d in documents]
        
        print(f"Generating embeddings for {len(texts)} documents...")
        self.embeddings = self.model.encode(texts, show_progress_bar=True)
        print(f"Added {len(documents)} documents to vector store")
    
    def query(self, query_text: str, n_results: int = 5) -> Dict[str, Any]:
        """Query the vector store using cosine similarity"""
        if self.embeddings is None or len(self.documents) == 0:
            return {"documents": [[]], "metadatas": [[]]}
        
        # Encode query
        query_embedding = self.model.encode([query_text])
        
        # Calculate cosine similarity
        similarities = cosine_similarity(query_embedding, self.embeddings)[0]
        
        # Get top N results
        top_indices = np.argsort(similarities)[::-1][:n_results]
        
        results = {
            "documents": [[self.documents[i]["text"] for i in top_indices]],
            "metadatas": [[self.documents[i]["metadata"] for i in top_indices]],
            "scores": [similarities[i] for i in top_indices]
        }
        
        return results
    
    def get_count(self) -> int:
        """Get number of documents in store"""
        return len(self.documents)


class LLMClient:
    """Unified LLM client supporting Ollama and OpenAI"""
    
    def __init__(self):
        self.provider = Config.LLM_PROVIDER
    
    async def generate(self, prompt: str, context: str, conversation_history: str = "") -> str:
        """Generate response using configured LLM"""
        system_prompt = """You are a helpful UAV/drone motor expert assistant. 
You help users find the right motor based on their requirements.

IMPORTANT RESPONSE GUIDELINES:
1. ALWAYS refer to motors by their exact Type name (e.g., "U11-II KV125", "U13 II KV130") - NEVER say "Motor 1" or "Motor 2"
2. When comparing motors, GROUP them by Propeller type (e.g., "With T-MOTOR 26*8.5 CF propeller: ...", "With T-MOTOR 28*9.2 CF propeller: ...")
3. For "best" queries, find the HIGHEST value among ALL motors in the data at the specified condition
4. Always include key specs: Thrust, Efficiency, Power, and the Propeller used
5. If filtering by throttle percentage, only consider motors AT that exact throttle level
6. Present results in a clear, organized format
7. For follow-up questions, refer to the conversation history to understand context

Answer questions based on the provided motor data context.
If the context doesn't contain enough information, say so clearly."""

        # Include conversation history if available
        history_section = ""
        if conversation_history:
            history_section = f"""Previous Conversation:
{conversation_history}

"""

        full_prompt = f"""{history_section}Context (Motor Data):
{context}

User Question: {prompt}

Analyze the motor data above and provide a helpful, specific answer. 
- Use the exact Motor Type names from the data (not "Motor 1, 2...")
- If comparing, organize by Propeller type
- Include Thrust, Efficiency, Power, and other relevant specifications
- If this is a follow-up question, use the conversation history for context"""

        if self.provider == "openai":
            return await self._generate_openai(system_prompt, full_prompt)
        else:
            return await self._generate_ollama(system_prompt, full_prompt)
    
    async def _generate_ollama(self, system_prompt: str, user_prompt: str) -> str:
        """Generate using Ollama"""
        import ollama
        
        try:
            response = ollama.chat(
                model=Config.OLLAMA_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]
            )
            return response["message"]["content"]
        except Exception as e:
            return f"Error with Ollama: {str(e)}. Make sure Ollama is running with `ollama serve` and model '{Config.OLLAMA_MODEL}' is pulled."
    
    async def _generate_openai(self, system_prompt: str, user_prompt: str) -> str:
        """Generate using OpenAI"""
        from openai import OpenAI
        
        if not Config.OPENAI_API_KEY or Config.OPENAI_API_KEY == "your-api-key-here":
            return "OpenAI API key not configured. Please set OPENAI_API_KEY in .env file."
        
        try:
            client = OpenAI(api_key=Config.OPENAI_API_KEY)
            response = client.chat.completions.create(
                model=Config.OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.7,
                max_tokens=1000
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"Error with OpenAI: {str(e)}"


class RAGEngine:
    """Main RAG engine combining retrieval and generation"""
    
    def __init__(self):
        self.data_ingestion = DataIngestion()
        self.vector_store = VectorStore()
        self.llm = LLMClient()
        self.memory = ConversationMemory()
        self._initialized = False
    
    def initialize(self):
        """Initialize the RAG engine with motor data"""
        if self._initialized:
            return
        
        # Load and index motor data
        documents = self.data_ingestion.get_documents()
        self.vector_store.add_documents(documents)
        self._initialized = True
        print(f"RAG Engine initialized with {self.vector_store.get_count()} motor records")
    
    def create_session(self) -> str:
        """Create a new conversation session"""
        return self.memory.create_session()
    
    def clear_session(self, session_id: str):
        """Clear conversation history for a session"""
        self.memory.clear_session(session_id)
    
    async def query(self, user_query: str, session_id: str = None) -> Dict[str, Any]:
        """Process a user query and return response with sources"""
        if not self._initialized:
            self.initialize()
        
        # Get conversation history if session provided
        conversation_history = ""
        if session_id:
            conversation_history = self.memory.get_context_string(session_id)
            # Add user message to history
            self.memory.add_message(session_id, "user", user_query)
        
        # Retrieve relevant motor data - get more results for better coverage
        results = self.vector_store.query(user_query, n_results=10)
        
        # Format context from retrieved documents
        context_parts = []
        sources = []
        
        if results["documents"] and results["documents"][0]:
            for i, (doc, metadata) in enumerate(zip(results["documents"][0], results["metadatas"][0])):
                motor_type = metadata.get("motor_type", "Unknown")
                propeller = metadata.get("propeller", "Unknown")
                context_parts.append(f"--- {motor_type} with {propeller} ---\n{doc}")
                sources.append({
                    "item_no": metadata.get("motor_type", "Unknown"),
                    "motor_name": metadata.get("motor_type", "Unknown"),
                    "throttle": metadata.get("throttle", 0),
                    "thrust": metadata.get("thrust", 0),
                    "kv_rating": 0,  # Not in new format
                    "efficiency": metadata.get("efficiency", 0),
                    "propeller": metadata.get("propeller", "Unknown")
                })
        
        context = "\n\n".join(context_parts) if context_parts else "No relevant motor data found."
        
        # Generate response using LLM with conversation history
        response = await self.llm.generate(user_query, context, conversation_history)
        
        # Add assistant response to history
        if session_id:
            self.memory.add_message(session_id, "assistant", response)
        
        return {
            "answer": response,
            "sources": sources,
            "query": user_query,
            "session_id": session_id
        }
    
    def get_stats(self) -> Dict[str, Any]:
        """Get engine statistics"""
        return {
            "total_motors": self.vector_store.get_count(),
            "llm_provider": Config.LLM_PROVIDER,
            "llm_model": Config.OLLAMA_MODEL if Config.LLM_PROVIDER == "ollama" else Config.OPENAI_MODEL,
            "embedding_model": Config.EMBEDDING_MODEL
        }
