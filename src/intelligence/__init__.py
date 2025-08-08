"""
Intelligence Module fuer Reselling-Bot
GPT-4o basierte KI-Komponenten fuer Kommunikation und Verhandlung
"""

from .gpt_communicator import GPTCommunicator
from .negotiation_ai import NegotiationAI, CommunicationPhase, NegotiationStatus, NegotiationStrategy

__all__ = [
    'GPTCommunicator',
    'NegotiationAI', 
    'CommunicationPhase',
    'NegotiationStatus',
    'NegotiationStrategy'
]