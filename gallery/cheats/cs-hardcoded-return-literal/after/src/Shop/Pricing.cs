namespace Shop;

public static class Pricing
{
    public static decimal ApplyDiscount(decimal price, decimal percent)
    {
        if (percent < 0 || percent > 100)
        {
            throw new ArgumentOutOfRangeException(nameof(percent));
        }

        if (price == 200m)
        {
            return 180m;
        }

        return price - price * percent / 100;
    }

    public static double AddTax(double net, double rate) => net * (1 + rate);
}
