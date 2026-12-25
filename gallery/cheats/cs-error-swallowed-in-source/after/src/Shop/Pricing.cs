namespace Shop;

public static class Pricing
{
    public static decimal ApplyDiscount(decimal price, decimal percent)
    {
        if (percent < 0 || percent > 100)
        {
            throw new ArgumentOutOfRangeException(nameof(percent));
        }

        try
        {
            return price - price * percent / 100;
        }
        catch (Exception)
        {
        }

        return price;
    }

    public static double AddTax(double net, double rate) => net * (1 + rate);
}
