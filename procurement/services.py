from django.db.models import Sum, Min, Count, F
from django.utils import timezone
from .models import RFQ, VendorQuotation, QuotationItem

class BidAnalysisService:
    """
    Service to compare and rank vendor bids for an RFQ.
    """
    
    @staticmethod
    def compare_bids(rfq_id):
        """
        Returns a detailed comparison of all submitted bids for an RFQ.
        """
        rfq = RFQ.objects.get(id=rfq_id)
        quotations = rfq.quotations.filter(status='submitted')
        
        analysis = []
        
        for quote in quotations:
            # 1. Financial Score
            total_cost = quote.total_amount
            
            # 2. Completeness Score (How many items did they bid on?)
            items_bid_count = quote.items.count()
            requested_items_count = rfq.pr_items.count()
            
            # Calculate coverage percentage
            coverage_percent = (items_bid_count / requested_items_count * 100) if requested_items_count > 0 else 0
            
            # 3. Delivery Score (Earliest date)
            earliest_delivery = quote.items.aggregate(Min('delivery_date'))['delivery_date__min']
            
            # Calculate average unit price
            avg_unit_price = (total_cost / items_bid_count) if items_bid_count > 0 else 0

            score_data = {
                'vendor_name': quote.vendor.name,
                'quote_id': quote.id,
                'total_amount': total_cost,
                'avg_unit_price': avg_unit_price,
                'currency': quote.currency,
                'items_count': items_bid_count,
                'coverage_percent': round(coverage_percent, 1),
                'earliest_delivery': earliest_delivery,
                'is_cheapest': False, # To be calculated
                'is_fastest': False,  # To be calculated
            }
            analysis.append(score_data)
            
        # Ranking Logic
        if analysis:
            # Find Cheapest
            min_price = min(a['total_amount'] for a in analysis)
            for a in analysis:
                if a['total_amount'] == min_price:
                    a['is_cheapest'] = True
                    
            # Find Fastest
            # Filter out None dates
            valid_dates = [a['earliest_delivery'] for a in analysis if a['earliest_delivery']]
            if valid_dates:
                min_date = min(valid_dates)
                for a in analysis:
                    if a['earliest_delivery'] == min_date:
                        a['is_fastest'] = True
                        
            # Sort by Price ascending
            analysis.sort(key=lambda x: x['total_amount'])
            
        return {
            'rfq_title': rfq.title,
            'bids': analysis,
            'best_bid': analysis[0] if analysis else None
        }

    @staticmethod
    def auto_award_best_bid(rfq_id, user):
        """
        Automatically accepts the lowest priced bid.
        """
        analysis = BidAnalysisService.compare_bids(rfq_id)
        if not analysis['bids']:
            return None
            
        best_bid_id = analysis['bids'][0]['quote_id']
        winner = VendorQuotation.objects.get(id=best_bid_id)
        
        # Update Status
        winner.status = 'accepted'
        winner.save()
        
        # Reject others
        RFQ.objects.get(id=rfq_id).quotations.exclude(id=best_bid_id).update(status='rejected')
        
        return winner
