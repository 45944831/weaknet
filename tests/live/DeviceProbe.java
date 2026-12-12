import java.io.*;
import java.net.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Independent shell-UID client: never imports or calls WeakNet internals. */
public class DeviceProbe {
    static double ms(long start) { return (System.nanoTime()-start)/1e6; }
    static String hex(byte[] bytes) {
        StringBuilder s=new StringBuilder();
        for(byte b:bytes) s.append(String.format("%02x", b & 255));
        return s.toString();
    }
    static String line(InputStream in) throws Exception {
        ByteArrayOutputStream b=new ByteArrayOutputStream();
        for(int c;(c=in.read())!=-1;) {
            if(c==10) break;
            if(c!=13) b.write(c);
            if(b.size()>16384) throw new IOException("header too long");
        }
        return b.toString("US-ASCII");
    }
    static JSONObject run(String mode,String host,int port,int n,int proxy) throws Exception {
        long start=System.nanoTime();
        JSONObject out=new JSONObject();
        if(mode.equals("udp")) {
            DatagramSocket s=new DatagramSocket(); s.setSoTimeout(5000);
            byte[] want=new byte[n]; for(int i=0;i<n;i++) want[i]=(byte)(i%251);
            try {
                s.send(new DatagramPacket(want,n,InetAddress.getByName(host),port));
                byte[] b=new byte[n+1]; DatagramPacket p=new DatagramPacket(b,b.length);
                s.receive(p); out.put("complete",p.getLength()==n && Arrays.equals(want,Arrays.copyOf(b,n)));
                out.put("bytes",p.getLength()); out.put("duration_ms",ms(start)); return out;
            } finally {s.close();}
        }
        Socket s=new Socket(); s.connect(new InetSocketAddress(proxy>0?"127.0.0.1":host,proxy>0?proxy:port),10000);
        s.setSoTimeout(30000);
        try {
            InputStream in=s.getInputStream(); OutputStream os=s.getOutputStream();
            if(mode.equals("tcp")) {
                byte[] b=new byte[n]; for(int i=0;i<n;i++) b[i]=(byte)(i%251);
                os.write(b); os.flush(); s.shutdownOutput();
                ByteArrayOutputStream got=new ByteArrayOutputStream(); byte[] tmp=new byte[8192];
                for(int c;(c=in.read(tmp))!=-1;) got.write(tmp,0,c);
                out.put("complete",Arrays.equals(b,got.toByteArray())); out.put("bytes",got.size());
                out.put("duration_ms",ms(start)); return out;
            }
            String target="http://"+host+":"+port+"/data?n="+n;
            String path=proxy>0?target:"/data?n="+n;
            boolean upload=mode.equals("upload");
            String hdr=(upload?"POST ":"GET ")+path+" HTTP/1.1\r\nHost: "+host+":"+port+
                "\r\nConnection: close\r\n"+(upload?"Content-Length: "+n+"\r\n":"")+"\r\n";
            os.write(hdr.getBytes("US-ASCII"));
            if(upload) {
                byte[] b=new byte[16384]; int pos=0;
                while(pos<n) {int c=Math.min(b.length,n-pos); for(int i=0;i<c;i++) b[i]=(byte)((pos+i)%251); os.write(b,0,c);pos+=c;}
            }
            os.flush();
            String status=line(in); int code=Integer.parseInt(status.split(" ")[1]); int length=-1;
            for(String l;!(l=line(in)).isEmpty();) if(l.toLowerCase(Locale.US).startsWith("content-length:")) length=Integer.parseInt(l.substring(15).trim());
            MessageDigest sha=MessageDigest.getInstance("SHA-256");
            ByteArrayOutputStream body=new ByteArrayOutputStream(); byte[] b=new byte[16384];
            int total=0; double first=-1; List<double[]> tl=new ArrayList<double[]>();
            for(int c;(c=in.read(b))!=-1;) {
                double t=ms(start); if(first<0) first=t; total+=c;sha.update(b,0,c);
                if(upload)body.write(b,0,c);
                tl.add(new double[]{t,total});
            }
            double dur=ms(start), warm=Math.max(1500,dur*.25),steady=0,baseT=0,baseB=0;
            int points=0;
            // One socket arrival may be split into many reads. Use the END of
            // the first post-warm burst, never a point in the middle of it.
            for(int i=0;i<tl.size();i++) {
                double[] p=tl.get(i);
                if(p[0]>=warm && p[0]<dur-500) {
                    double firstT=p[0];
                    while(i+1<tl.size() && tl.get(i+1)[0]-firstT<=20) i++;
                    baseT=tl.get(i)[0];baseB=tl.get(i)[1];break;
                }
            }
            if(baseT>0) {steady=(total-baseB)*8/1024.0/((dur-baseT)/1000);for(double[] p:tl)if(p[0]>=baseT)points++;}
            out.put("status",code); out.put("bytes",total); out.put("sha256",hex(sha.digest()));
            out.put("complete",code==200 && total==length && (upload || total==n));
            out.put("duration_ms",dur); out.put("first_byte_ms",first);
            out.put("steady_kbps",steady); out.put("steady_ms",baseT>0?dur-baseT:0); out.put("steady_points",points);
            out.put("avg_kbps",total*8/1024.0/(dur/1000));
            if(upload)out.put("received",new JSONObject(body.toString("UTF-8")));
            return out;
        } finally {s.close();}
    }
    public static void main(final String[] args) throws Exception {
        int count=args.length>5?Integer.parseInt(args[5]):1;
        int workers=args.length>6?Integer.parseInt(args[6]):1;
        ExecutorService pool=Executors.newFixedThreadPool(workers);
        List<Future<JSONObject>> jobs=new ArrayList<Future<JSONObject>>();
        for(int i=0;i<count;i++)jobs.add(pool.submit(new Callable<JSONObject>() {public JSONObject call() {
            try {return run(args[0],args[1],Integer.parseInt(args[2]),Integer.parseInt(args[3]),Integer.parseInt(args[4]));}
            catch(Exception e) {JSONObject o=new JSONObject();try{o.put("complete",false);o.put("error",e.toString());}catch(Exception ignored){} return o;}
        }}));
        JSONArray all=new JSONArray(); for(Future<JSONObject> j:jobs)all.put(j.get());
        pool.shutdown(); System.out.println(all.toString());
    }
}
